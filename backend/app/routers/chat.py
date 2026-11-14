from fastapi import APIRouter, Request

from ..dependencies import OllamaClient, Repository
from ..schemas import ChatRequest
from ..services import send_message
from ..streaming import EventStreamResponse

router = APIRouter(tags=["chat"])


@router.post("/chat", response_class=EventStreamResponse, status_code=200)
async def chat(
    payload: ChatRequest, request: Request, repository: Repository, client: OllamaClient
) -> EventStreamResponse:
    events = await send_message(payload, repository, client)
    return EventStreamResponse(request, events)
