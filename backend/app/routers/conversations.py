from uuid import UUID

from fastapi import APIRouter, Response, status

from app.dependencies import ConversationRepositoryDep
from app.models import Conversation, Message
from app.schemas import (
    ConversationCreate,
    ConversationRename,
    ConversationResponse,
    MessageResponse,
)


router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    repository: ConversationRepositoryDep, payload: ConversationCreate | None = None
) -> Conversation:
    return await repository.create(payload.title if payload else "New chat")


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(repository: ConversationRepositoryDep) -> list[Conversation]:
    return await repository.list_conversations()


@router.get("/{conversation_id}/messages", response_model=list[MessageResponse])
async def list_messages(conversation_id: UUID, repository: ConversationRepositoryDep) -> list[Message]:
    _, messages = await repository.snapshot(conversation_id)
    return messages


@router.patch("/{conversation_id}", response_model=ConversationResponse)
async def rename_conversation(
    conversation_id: UUID, payload: ConversationRename, repository: ConversationRepositoryDep
) -> Conversation:
    return await repository.rename(conversation_id, payload.title)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: UUID, repository: ConversationRepositoryDep) -> Response:
    await repository.delete(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
