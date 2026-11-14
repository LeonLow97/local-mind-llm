import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass

import httpx

from app.config import chat_timeout_seconds


class OllamaError(Exception):
    """An upstream failure with a safe, public-facing message."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class OllamaChunk:
    thinking: str = ""
    content: str = ""


async def stream_reply(
    messages: list[dict[str, str]], client: httpx.AsyncClient, *, model: str, think: bool,
) -> AsyncGenerator[OllamaChunk, None]:
    try:
        async with client.stream(
            "POST", "api/chat",
            json={
                "model": model,
                "messages": messages,
                **({"think": True} if think else {}),
                "stream": True,
            },
            timeout=httpx.Timeout(chat_timeout_seconds(), connect=5.0, write=5.0, pool=5.0),
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                try:
                    packet = json.loads(line)
                    if not isinstance(packet, dict):
                        raise ValueError
                    if "error" in packet:
                        raise OllamaError(502, "Local model request failed. Please try again.")
                    done = packet.get("done", False)
                    message = packet.get("message", {} if done is True else None)
                    if not isinstance(done, bool) or not isinstance(message, dict):
                        raise ValueError
                    thinking = message.get("thinking", "")
                    content = message.get("content", "")
                    if not isinstance(thinking, str) or not isinstance(content, str):
                        raise ValueError
                except (ValueError, TypeError) as error:
                    raise OllamaError(502, "Local model returned an invalid response.") from error
                if thinking or content:
                    yield OllamaChunk(thinking=thinking, content=content)
                if done:
                    return
    except httpx.TimeoutException as error:
        raise OllamaError(504, "Local model request timed out. Please try again.") from error
    except httpx.HTTPStatusError as error:
        raise OllamaError(502, "Local model request failed. Please try again.") from error
    except httpx.RequestError as error:
        raise OllamaError(503, "Local model is unavailable. Please try again.") from error
    raise OllamaError(502, "Local model response ended before completion. Please try again.")
