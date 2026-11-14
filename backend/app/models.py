from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Source:
    citation: int
    chunk_id: UUID
    document_id: UUID
    filename: str
    chunk_index: int
    score: float
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Message:
    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    sources: list[Source] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TextChunk:
    content: str
    chunk_index: int
    document_id: UUID | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EmbeddedChunk:
    chunk: TextChunk
    embedding: list[float]


@dataclass(frozen=True, slots=True)
class SearchResult:
    chunk_id: UUID
    content: str
    score: float
    document_id: UUID
    chunk_index: int
    metadata: dict[str, object] = field(default_factory=dict)


DocumentStatus = Literal["pending", "processing", "completed", "failed"]


@dataclass(frozen=True, slots=True)
class Document:
    id: UUID
    filename: str
    storage_name: str
    content_type: str
    size_bytes: int
    status: DocumentStatus
    chunk_count: int
    error: str | None
    created_at: datetime
    updated_at: datetime
