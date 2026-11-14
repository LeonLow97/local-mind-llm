from collections.abc import AsyncGenerator
from contextlib import aclosing

import httpx

from app.config import ChatHistorySettings
from app.repositories.conversations import ConversationRepository
from app.schemas import (
    ChatEvent,
    ChatRequest,
    ContentEvent,
    DoneEvent,
    SourceResponse,
    SourcesEvent,
    ThinkingEvent,
)
from app.services.models import ModelService
from app.services.ollama import OllamaError, stream_reply
from app.services.prompts import build_messages
from app.services.retrieval import RetrievalService


async def create_chat_stream(
    request: ChatRequest, repository: ConversationRepository, client: httpx.AsyncClient,
    retriever: RetrievalService,
) -> AsyncGenerator[ChatEvent, None]:
    # Validate before sending SSE headers, then release the DB connection.
    history_settings = ChatHistorySettings.from_environment()
    conversation, history = await repository.snapshot(
        request.conversation_id, max_messages=history_settings.max_messages,
    )
    scope = await retriever.scope(request.document_ids)
    model = await ModelService(client).validate(request.model)

    async def generate_events() -> AsyncGenerator[ChatEvent, None]:
        retrieved_context = await retriever.retrieve(request.message, scope)
        if scope:
            yield SourcesEvent(sources=[SourceResponse.model_validate(source) for source in retrieved_context.sources])
        model_messages = build_messages(
            history, request.message, retrieved_context,
            history_char_limit=history_settings.max_characters,
        )
        answer_chunks: list[str] = []
        async with aclosing(stream_reply(model_messages, client, model=model.name, think=model.thinking)) as upstream:
            async for chunk in upstream:
                if chunk.thinking:
                    yield ThinkingEvent(text=chunk.thinking)
                if chunk.content:
                    answer_chunks.append(chunk.content)
                    yield ContentEvent(text=chunk.content)
        reply = "".join(answer_chunks)
        if not reply.strip():
            raise OllamaError(502, "Local model returned an invalid response.")
        assistant_id = await repository.save_exchange(
            conversation.id, conversation.updated_at, request.message, reply, not history,
            sources=retrieved_context.sources,
        )
        yield DoneEvent(assistant_message_id=assistant_id)

    return generate_events()
