import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager

import asyncpg
import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import ChatHistorySettings, UploadSettings, chat_timeout_seconds
from app.database import create_database_pool
from app.middleware.upload_limits import UploadBodyLimitMiddleware
from app.repositories.conversations import ConversationChanged, ConversationNotFound
from app.repositories.documents import DocumentNotFound, DocumentRepository
from app.repositories.vectors import VectorRepository, create_qdrant_client
from app.routers import chat, conversations, documents, models
from app.services.documents import DocumentError, DocumentService
from app.services.ollama import OllamaError
from app.services.retrieval import RetrievalError
from app.services.vectors import VectorService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    ChatHistorySettings.from_environment()
    chat_timeout_seconds()
    async with AsyncExitStack() as resources:
        database_pool = await create_database_pool()
        resources.push_async_callback(database_pool.close)
        app.state.pool = database_pool
        ollama_client = await resources.enter_async_context(
            httpx.AsyncClient(
                base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/"),
                timeout=httpx.Timeout(120.0, connect=5.0, write=5.0, pool=5.0),
                trust_env=False,
            )
        )
        app.state.ollama_client = ollama_client
        qdrant_client = create_qdrant_client()
        resources.push_async_callback(qdrant_client.close)
        app.state.qdrant_client = qdrant_client
        document_service = DocumentService(
            DocumentRepository(database_pool),
            VectorService(VectorRepository(qdrant_client), ollama_client),
            UploadSettings.from_environment(),
        )
        resources.push_async_callback(document_service.close)
        app.state.documents = document_service
        await document_service.initialize()
        yield


app = FastAPI(title="LocalMind Chat", version="0.1.0", lifespan=lifespan)
app.add_middleware(UploadBodyLimitMiddleware, max_file_bytes=UploadSettings.from_environment().max_size_bytes)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if origin.strip()
    ],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(ConversationNotFound)
async def conversation_not_found(request: Request, error: ConversationNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Conversation not found."})


@app.exception_handler(ConversationChanged)
async def conversation_changed(request: Request, error: ConversationChanged) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "Conversation changed. Reload it and try again."})


@app.exception_handler(OllamaError)
@app.exception_handler(RetrievalError)
async def upstream_service_error(request: Request, error: OllamaError | RetrievalError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


@app.exception_handler(DocumentNotFound)
async def document_not_found(request: Request, error: DocumentNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Document not found."})


@app.exception_handler(DocumentError)
async def document_error(request: Request, error: DocumentError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


async def database_error(request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Conversation storage is unavailable. Please try again."})


for database_exception in (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
    app.add_exception_handler(database_exception, database_error)


app.include_router(conversations.router)
app.include_router(chat.router)
app.include_router(documents.router)
app.include_router(models.router)
