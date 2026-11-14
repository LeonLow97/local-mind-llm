from collections.abc import AsyncGenerator
from contextlib import aclosing

import httpx

from .ollama import OllamaError, stream_reply
from .repositories import ConversationRepository
from .schemas import ChatEvent, ChatRequest, ContentEvent, DoneEvent, ThinkingEvent


async def send_message(
    request: ChatRequest, repository: ConversationRepository, client: httpx.AsyncClient
) -> AsyncGenerator[ChatEvent, None]:
    # Validate before sending SSE headers, then release the DB connection.
    conversation, history = await repository.snapshot(request.conversation_id)
    context = [{"role": message.role, "content": message.content} for message in history]
    context.append({"role": "user", "content": request.message})

    async def events() -> AsyncGenerator[ChatEvent, None]:
        answer: list[str] = []
        async with aclosing(stream_reply(context, client)) as upstream:
            async for chunk in upstream:
                if chunk.thinking:
                    yield ThinkingEvent(text=chunk.thinking)
                if chunk.content:
                    answer.append(chunk.content)
                    yield ContentEvent(text=chunk.content)
        reply = "".join(answer)
        if not reply.strip():
            raise OllamaError(502, "Local model returned an invalid response.")
        assistant_id = await repository.save_exchange(
            conversation.id, conversation.updated_at, request.message, reply, not history
        )
        yield DoneEvent(assistant_message_id=assistant_id)

    return events()
