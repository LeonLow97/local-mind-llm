from typing import Annotated

import asyncpg
import httpx
from fastapi import Depends, Request
from qdrant_client import AsyncQdrantClient

from .repositories import ConversationRepository
from .document_service import DocumentService
from .vector_repository import VectorRepository
from .vector_service import VectorService


def get_pool(request: Request) -> asyncpg.Pool:
    return request.app.state.pool


def get_ollama_client(request: Request) -> httpx.AsyncClient:
    return request.app.state.ollama_client


def get_repository(pool: Annotated[asyncpg.Pool, Depends(get_pool)]) -> ConversationRepository:
    return ConversationRepository(pool)


Repository = Annotated[ConversationRepository, Depends(get_repository)]
OllamaClient = Annotated[httpx.AsyncClient, Depends(get_ollama_client)]


def get_qdrant_client(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant_client


def get_vector_service(
    client: Annotated[AsyncQdrantClient, Depends(get_qdrant_client)],
    ollama_client: OllamaClient,
) -> VectorService:
    return VectorService(VectorRepository(client), ollama_client)


def get_document_service(request: Request) -> DocumentService:
    return request.app.state.documents


Documents = Annotated[DocumentService, Depends(get_document_service)]
