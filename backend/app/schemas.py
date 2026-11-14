from datetime import datetime
from typing import Annotated
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from .models import DocumentStatus

ConversationTitle = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=120)
]


class ChatRequest(BaseModel):
    conversation_id: UUID
    message: Annotated[
        str,
        StringConstraints(strict=True, strip_whitespace=True, min_length=1),
    ]


class ThinkingEvent(BaseModel):
    type: Literal["thinking"] = "thinking"
    text: str


class ContentEvent(BaseModel):
    type: Literal["content"] = "content"
    text: str


class DoneEvent(BaseModel):
    type: Literal["done"] = "done"
    assistant_message_id: UUID


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    message: str
    status_code: int


ChatEvent = ThinkingEvent | ContentEvent | DoneEvent | ErrorEvent


class ConversationCreate(BaseModel):
    title: ConversationTitle = "New chat"


class ConversationRename(BaseModel):
    title: ConversationTitle


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    status: DocumentStatus
    chunk_count: int
    error: str | None
    created_at: datetime
    updated_at: datetime
