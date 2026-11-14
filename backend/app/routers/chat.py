from fastapi import APIRouter, Request

from app.dependencies import ConversationRepositoryDep, OllamaClientDep, RetrievalServiceDep
from app.schemas import ChatRequest
from app.services.chat import create_chat_stream
from app.streaming import EventStreamResponse


router = APIRouter(tags=["chat"])


@router.post("/chat", response_class=EventStreamResponse, status_code=200)
async def chat(
    payload: ChatRequest, request: Request, repository: ConversationRepositoryDep, client: OllamaClientDep,
    retriever: RetrievalServiceDep,
) -> EventStreamResponse:
    events = await create_chat_stream(payload, repository, client, retriever)
    return EventStreamResponse(request, events)
