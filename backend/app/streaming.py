import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import suppress

import anyio
import asyncpg
from fastapi import Request
from starlette.responses import StreamingResponse
from starlette.types import Send

from app.repositories.conversations import ConversationChanged, ConversationNotFound
from app.schemas import ChatEvent, ErrorEvent
from app.services.ollama import OllamaError
from app.services.retrieval import RetrievalError


logger = logging.getLogger(__name__)


def error_event(error: Exception) -> ErrorEvent:
    if isinstance(error, (OllamaError, RetrievalError)):
        return ErrorEvent(message=str(error), status_code=error.status_code)
    if isinstance(error, ConversationNotFound):
        return ErrorEvent(message="Conversation not found.", status_code=404)
    if isinstance(error, ConversationChanged):
        return ErrorEvent(message="Conversation changed. Reload it and try again.", status_code=409)
    if isinstance(error, (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)):
        logger.exception("Chat persistence failed")
        return ErrorEvent(message="Conversation storage is unavailable. Please try again.", status_code=503)
    logger.exception("Chat stream failed")
    return ErrorEvent(message="Could not complete the response. Please try again.", status_code=500)


def encode_event(event: ChatEvent) -> str:
    return f"event: {event.type}\ndata: {event.model_dump_json()}\n\n"


async def stream_events(request: Request, events: AsyncGenerator[ChatEvent, None]) -> AsyncGenerator[str, None]:
    pending: asyncio.Task[ChatEvent] | None = None
    heartbeat = time.monotonic()
    try:
        yield ": connected\n\n"
        while True:
            if await request.is_disconnected():
                return
            if pending is None:
                pending = asyncio.create_task(anext(events))
            ready, _ = await asyncio.wait({pending}, timeout=0.1)
            # Also detect disconnects while the upstream is waiting for a token.
            if await request.is_disconnected():
                return
            if not ready:
                if time.monotonic() - heartbeat >= 10:
                    heartbeat = time.monotonic()
                    yield ": keep-alive\n\n"
                continue
            task, pending = pending, None
            try:
                event = task.result()
            except StopAsyncIteration:
                return
            except Exception as error:
                yield encode_event(error_event(error))
                return
            heartbeat = time.monotonic()
            yield encode_event(event)
            if event.type in ("done", "error"):
                return
    finally:
        # Shield cleanup from Starlette's disconnect cancellation scope.
        with anyio.CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await events.aclose()


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"

    def __init__(self, request: Request, events: AsyncGenerator[ChatEvent, None]) -> None:
        self.events = stream_events(request, events)
        super().__init__(self.events, headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        })

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # A failed downstream send can leave the iterator suspended at yield.
            with anyio.CancelScope(shield=True):
                with suppress(asyncio.CancelledError):
                    await self.events.aclose()
