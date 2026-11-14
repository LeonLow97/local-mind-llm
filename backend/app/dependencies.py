from typing import Annotated

import asyncpg
import httpx
from fastapi import Depends, Request

from .repositories import ConversationRepository


def get_pool(request: Request) -> asyncpg.Pool:
    return request.app.state.pool


def get_ollama_client(request: Request) -> httpx.AsyncClient:
    return request.app.state.ollama_client


def get_repository(pool: Annotated[asyncpg.Pool, Depends(get_pool)]) -> ConversationRepository:
    return ConversationRepository(pool)


Repository = Annotated[ConversationRepository, Depends(get_repository)]
OllamaClient = Annotated[httpx.AsyncClient, Depends(get_ollama_client)]
