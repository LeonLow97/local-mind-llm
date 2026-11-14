from typing import Annotated

import asyncpg
import httpx
from fastapi import Depends, Request
from qdrant_client import AsyncQdrantClient

from app.repositories.conversations import ConversationRepository
from app.repositories.documents import DocumentRepository
from app.repositories.vectors import VectorRepository
from app.services.documents import DocumentService
from app.services.retrieval import RetrievalService
from app.services.vectors import VectorService


def get_database_pool(request: Request) -> asyncpg.Pool:
    return request.app.state.pool


def get_ollama_client(request: Request) -> httpx.AsyncClient:
    return request.app.state.ollama_client


def get_conversation_repository(pool: Annotated[asyncpg.Pool, Depends(get_database_pool)]) -> ConversationRepository:
    return ConversationRepository(pool)


ConversationRepositoryDep = Annotated[ConversationRepository, Depends(get_conversation_repository)]
OllamaClientDep = Annotated[httpx.AsyncClient, Depends(get_ollama_client)]


def get_qdrant_client(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant_client


def get_vector_service(
    client: Annotated[AsyncQdrantClient, Depends(get_qdrant_client)],
    ollama_client: OllamaClientDep,
) -> VectorService:
    return VectorService(VectorRepository(client), ollama_client)


def get_document_service(request: Request) -> DocumentService:
    return request.app.state.documents


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


def get_retrieval_service(
    pool: Annotated[asyncpg.Pool, Depends(get_database_pool)],
    vectors: Annotated[VectorService, Depends(get_vector_service)],
) -> RetrievalService:
    return RetrievalService(DocumentRepository(pool), vectors)


RetrievalServiceDep = Annotated[RetrievalService, Depends(get_retrieval_service)]
