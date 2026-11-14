import asyncio
import os
from dataclasses import dataclass

import httpx

from app.schemas import ChatModelResponse, ModelsResponse
from app.services.ollama import OllamaError


def default_chat_model() -> str:
    return os.getenv("OLLAMA_MODEL", "qwen3:4b")


@dataclass(frozen=True, slots=True)
class ChatModel:
    name: str
    thinking: bool


class ModelService:
    """Discover installed chat models without loading or downloading them."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _request(self, method: str, path: str, payload: dict[str, str] | None = None) -> dict:
        try:
            response = await self.client.request(method, path, timeout=10.0, json=payload)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or "error" in data:
                raise ValueError
            return data
        except httpx.TimeoutException as error:
            raise OllamaError(504, "Model discovery timed out. Please refresh the models and try again.") from error
        except httpx.HTTPStatusError as error:
            raise OllamaError(502, "Could not read local models. Please refresh the models and try again.") from error
        except httpx.RequestError as error:
            raise OllamaError(503, "Ollama is unavailable. Check that it is running and refresh the models.") from error
        except (ValueError, TypeError) as error:
            raise OllamaError(502, "Ollama returned invalid model information.") from error

    async def _names(self, path: str) -> list[str]:
        data = await self._request("GET", path)
        entries = data.get("models")
        if not isinstance(entries, list) or any(
            not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip()
            for entry in entries
        ):
            raise OllamaError(502, "Ollama returned invalid model information.")
        return list(dict.fromkeys(entry["name"] for entry in entries))

    async def _capabilities(self, name: str) -> list[str]:
        data = await self._request("POST", "api/show", {"model": name})
        capabilities = data.get("capabilities")
        if not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities):
            raise OllamaError(502, "Could not verify model capabilities. Check your Ollama version.")
        return capabilities

    async def list_models(self) -> ModelsResponse:
        try:
            # Bound the whole scan as well as each request, even with many models.
            async with asyncio.timeout(25):
                installed = await self._names("api/tags")
                loaded = set(await self._names("api/ps"))
                models = []
                for name in sorted(installed):
                    if "completion" in await self._capabilities(name):
                        models.append(ChatModelResponse(name=name, loaded=name in loaded))
                return ModelsResponse(models=models, default_model=default_chat_model())
        except TimeoutError as error:
            raise OllamaError(504, "Model discovery timed out. Please refresh the models and try again.") from error

    async def validate(self, name: str | None) -> ChatModel:
        selected = name if name is not None else default_chat_model()
        if selected not in await self._names("api/tags"):
            raise OllamaError(400, "Selected model is not installed. Refresh the models and choose an available model.")
        capabilities = await self._capabilities(selected)
        if "completion" not in capabilities:
            raise OllamaError(400, "Selected model does not support chat. Choose a chat model.")
        return ChatModel(name=selected, thinking="thinking" in capabilities)
