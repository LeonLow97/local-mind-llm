import json
import unittest
from unittest.mock import patch

import httpx

from app.dependencies import get_ollama_client
from app.main import app
from app.services.models import ModelService
from app.services.ollama import OllamaError, stream_reply


class ModelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.installed = ["qwen3:4b", "deepseek-r1:8b", "embeddinggemma:latest", "plain-chat:latest"]
        self.loaded = ["qwen3:4b", "embeddinggemma:latest"]
        self.capabilities = {
            "qwen3:4b": ["completion", "thinking"],
            "deepseek-r1:8b": ["completion", "thinking"],
            "embeddinggemma:latest": ["embedding"],
            "plain-chat:latest": ["completion"],
        }
        self.requests: list[httpx.Request] = []
        self.failure_path = "/api/tags"
        self.failure: httpx.Response | Exception | None = None

        async def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if request.url.path == self.failure_path and self.failure is not None:
                if isinstance(self.failure, Exception):
                    raise self.failure
                return self.failure
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": name} for name in self.installed]})
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": [{"name": name} for name in self.loaded]})
            if request.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": self.capabilities[json.loads(request.content)["model"]]})
            self.fail(f"Unexpected request {request.method} {request.url}")

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://ollama.test")
        self.addAsyncCleanup(self.client.aclose)
        self.service = ModelService(self.client)

    async def test_models_endpoint_reports_installed_and_loaded_chat_models_only(self) -> None:
        app.dependency_overrides[get_ollama_client] = lambda: self.client
        self.addCleanup(app.dependency_overrides.clear)
        with patch.dict("os.environ", {"OLLAMA_MODEL": "qwen3:4b"}):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as browser:
                response = await browser.get("/models")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "default_model": "qwen3:4b",
            "models": [
                {"name": "deepseek-r1:8b", "installed": True, "loaded": False},
                {"name": "plain-chat:latest", "installed": True, "loaded": False},
                {"name": "qwen3:4b", "installed": True, "loaded": True},
            ],
        })
        self.assertEqual([request.url.path for request in self.requests[:2]], ["/api/tags", "/api/ps"])

    async def test_default_switching_and_unloaded_models(self) -> None:
        with patch.dict("os.environ", {"OLLAMA_MODEL": "qwen3:4b"}):
            self.assertEqual((await self.service.validate(None)).name, "qwen3:4b")
        for name in ["qwen3:4b", "deepseek-r1:8b", "plain-chat:latest"]:
            with self.subTest(name=name):
                model = await self.service.validate(name)
                self.assertEqual(model.name, name)
                self.assertEqual(model.thinking, name != "plain-chat:latest")
        self.assertFalse(any(request.url.path in ["/api/chat", "/api/pull"] for request in self.requests))

    async def test_embedding_only_and_uninstalled_models_are_rejected(self) -> None:
        for name in ["embeddinggemma:latest", "missing:latest"]:
            with self.subTest(name=name), self.assertRaises(OllamaError) as caught:
                await self.service.validate(name)
            self.assertEqual(caught.exception.status_code, 400)

    async def test_list_is_dynamic_and_can_be_empty(self) -> None:
        self.installed = []
        self.assertEqual((await self.service.list_models()).models, [])
        self.installed = ["deepseek-r1:8b"]
        self.loaded = ["deepseek-r1:8b"]
        models = (await self.service.list_models()).models
        self.assertEqual(len(models), 1)
        self.assertTrue(models[0].loaded)

    async def test_discovery_failures_are_safe_for_each_upstream_endpoint(self) -> None:
        for path in ["/api/tags", "/api/ps", "/api/show"]:
            self.failure_path = path
            for failure, status in [
                (httpx.ConnectError("private address"), 503),
                (httpx.ReadTimeout("private timeout"), 504),
                (httpx.Response(500, json={"error": "private path"}), 502),
                (httpx.Response(200, content=b"private invalid JSON"), 502),
            ]:
                with self.subTest(path=path, failure=failure):
                    self.failure = failure
                    with self.assertRaises(OllamaError) as caught:
                        await self.service.list_models()
                    self.assertEqual(caught.exception.status_code, status)
                    self.assertNotIn("private", str(caught.exception))

    async def test_model_endpoint_connection_failure_uses_normal_http_error(self) -> None:
        self.failure = httpx.ConnectError("private socket path")
        app.dependency_overrides[get_ollama_client] = lambda: self.client
        self.addCleanup(app.dependency_overrides.clear)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as browser:
            response = await browser.get("/models")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)

    async def test_invalid_metadata_fails_closed(self) -> None:
        for path, payloads in [
            ("/api/tags", [{}, {"models": [None]}, {"models": [{"name": ""}]}, {"models": "bad"}]),
            ("/api/ps", [{"models": [{}]}]),
            ("/api/show", [{}, {"capabilities": "completion"}, {"capabilities": [1]}]),
        ]:
            self.failure_path = path
            for payload in payloads:
                self.failure = httpx.Response(200, json=payload)
                with self.subTest(path=path, payload=payload), self.assertRaises(OllamaError) as caught:
                    await self.service.list_models()
                self.assertEqual(caught.exception.status_code, 502)

    async def test_stream_accepts_native_thinking_and_answer_only_models(self) -> None:
        for name in ["qwen3:4b", "deepseek-r1:8b", "plain-chat:latest"]:
            model = await self.service.validate(name)
            requests: list[httpx.Request] = []

            def handle(request: httpx.Request) -> httpx.Response:
                requests.append(request)
                packets = [{"message": {"content": "Final answer"}, "done": True}]
                if model.thinking:
                    packets.insert(0, {"message": {"thinking": "A thought"}, "done": False})
                return httpx.Response(200, content="\n".join(json.dumps(packet) for packet in packets))

            async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://ollama.test") as client:
                chunks = [chunk async for chunk in stream_reply([], client, model=model.name, think=model.thinking)]
            self.assertEqual("".join(chunk.content for chunk in chunks), "Final answer")
            self.assertEqual("".join(chunk.thinking for chunk in chunks), "A thought" if model.thinking else "")
            payload = json.loads(requests[0].content)
            self.assertEqual(payload["model"], name)
            self.assertTrue(payload["stream"])
            self.assertEqual("think" in payload, model.thinking)
            self.assertEqual(requests[0].extensions["timeout"]["read"], 300.0)
