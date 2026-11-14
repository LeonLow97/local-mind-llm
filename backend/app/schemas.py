from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models import DocumentStatus


ConversationTitle = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=120)
]


class ChatRequest(BaseModel):
    conversation_id: UUID
    model: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200)] | None = None
    document_ids: Annotated[list[UUID], Field(max_length=100)] | None = None
    message: Annotated[
        str,
        StringConstraints(strict=True, strip_whitespace=True, min_length=1),
    ]


class ChatModelResponse(BaseModel):
    name: str
    installed: bool = True
    loaded: bool


class ModelsResponse(BaseModel):
    models: list[ChatModelResponse]
    default_model: str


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


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    citation: int
    chunk_id: UUID
    document_id: UUID
    filename: str
    chunk_index: int
    score: float
    metadata: dict[str, object] = Field(default_factory=dict)


class SourcesEvent(BaseModel):
    type: Literal["sources"] = "sources"
    sources: list[SourceResponse]


ChatEvent = ThinkingEvent | ContentEvent | DoneEvent | ErrorEvent | SourcesEvent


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
    sources: list[SourceResponse] = Field(default_factory=list)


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
