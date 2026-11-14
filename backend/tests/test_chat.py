import asyncio
import json
import os
import unittest
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import asyncpg
import httpx

from app.dependencies import get_database_pool, get_ollama_client, get_retrieval_service
from app.main import app, lifespan
from app.repositories.conversations import ConversationRepository
from app.repositories.documents import DocumentRepository
from app.services.retrieval import RetrievalService


class ChatTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.test_database_url = os.getenv(
            "TEST_DATABASE_URL", "postgresql://llm:llm_local@localhost:5432/llm_chat_test"
        )
        self.pool = await asyncpg.create_pool(self.test_database_url, min_size=1, max_size=5)
        self.owned_ids: list[UUID] = []
        self.addAsyncCleanup(self.pool.close)
        self.addAsyncCleanup(self.clean_conversations)
        model_env = patch.dict(os.environ, {"OLLAMA_MODEL": "qwen3:4b"})
        model_env.start()
        self.addCleanup(model_env.stop)
        self.ollama_requests: list[httpx.Request] = []
        self.ollama_status = 200
        self.ollama_body = json.dumps({"message": {"content": "A load balancer distributes traffic."}}).encode()
        self.ollama_failure: type[httpx.RequestError] | None = None
        self.before_reply: Callable[[], Awaitable[None]] | None = None
        self.ollama_stream: httpx.AsyncByteStream | None = None
        self.installed_models = ["qwen3:4b", "deepseek-r1:8b", "another-local-model", "embeddinggemma:latest"]
        self.loaded_models = ["qwen3:4b"]

        async def handle_ollama(request: httpx.Request) -> httpx.Response:
            if request.url.path in ("/api/tags", "/api/ps"):
                names = self.installed_models if request.url.path == "/api/tags" else self.loaded_models
                return httpx.Response(200, json={"models": [{"name": name} for name in names]})
            if request.url.path == "/api/show":
                name = json.loads(request.content)["model"]
                capabilities = ["embedding"] if name == "embeddinggemma:latest" else ["completion", "thinking"]
                return httpx.Response(200, json={"capabilities": capabilities})
            self.ollama_requests.append(request)
            if self.before_reply:
                await self.before_reply()
            else:
                # The application must return every DB connection before inference.
                self.assertEqual(self.pool.get_idle_size(), self.pool.get_size())
            if self.ollama_failure:
                raise self.ollama_failure("private upstream failure details", request=request)
            if self.ollama_stream is not None:
                return httpx.Response(self.ollama_status, stream=self.ollama_stream)
            body = self.ollama_body
            try:
                packet = json.loads(body)
                if isinstance(packet, dict):
                    packet["done"] = True
                    body = json.dumps(packet).encode()
            except ValueError:
                pass
            return httpx.Response(self.ollama_status, content=body + b"\n")

        ollama_client = httpx.AsyncClient(
            transport=httpx.MockTransport(handle_ollama), base_url="http://ollama.test:11434"
        )
        self.addAsyncCleanup(ollama_client.aclose)
        app.dependency_overrides[get_ollama_client] = lambda: ollama_client
        app.dependency_overrides[get_database_pool] = lambda: self.pool
        vectors = AsyncMock()
        vectors.search.return_value = []
        self.retriever = RetrievalService(DocumentRepository(self.pool), vectors)
        app.dependency_overrides[get_retrieval_service] = lambda: self.retriever
        self.addCleanup(app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(self.client.aclose)
        self.conversation_id = await self.create_conversation()

    async def clean_conversations(self) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute("DELETE FROM conversations WHERE id = ANY($1::uuid[])", self.owned_ids)

    async def create_conversation(self, title: str = "New chat") -> str:
        response = await self.client.post("/conversations", json={"title": title})
        self.assertEqual(response.status_code, 201, response.text)
        conversation_id = response.json()["id"]
        self.owned_ids.append(UUID(conversation_id))
        return conversation_id

    async def chat(self, message: object, conversation_id: str | None = None) -> httpx.Response:
        return await self.client.post("/chat", json={
            "conversation_id": conversation_id or self.conversation_id, "message": message
        })

    async def history(self, conversation_id: str | None = None) -> list[dict]:
        response = await self.client.get(f"/conversations/{conversation_id or self.conversation_id}/messages")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def events(self, response: httpx.Response) -> list[dict]:
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/event-stream", response.headers["content-type"])
        events = []
        for frame in response.text.split("\n\n"):
            lines = frame.splitlines()
            data = [line[6:] for line in lines if line.startswith("data: ")]
            if data:
                event = json.loads("\n".join(data))
                self.assertIn(f"event: {event['type']}", lines)
                events.append(event)
        return events

    def assert_stream_error(self, response: httpx.Response, status: int) -> dict:
        events = self.events(response)
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(events[-1]["status_code"], status)
        self.assertFalse(any(event["type"] == "done" for event in events))
        self.assertNotIn("private", response.text)
        return events[-1]


class ChatTests(ChatTestCase):
    async def test_inference_uses_bounded_recent_history_without_removing_saved_messages(self) -> None:
        await self.chat('First question')
        await self.chat('Second question')
        with patch.dict(os.environ, {'CHAT_HISTORY_MAX_EXCHANGES': '1'}):
            await self.chat('Current question')
        messages = json.loads(self.ollama_requests[-1].content)['messages']
        self.assertEqual([message['content'] for message in messages[1:]], [
            'Second question', 'A load balancer distributes traffic.', 'Current question',
        ])
        self.assertEqual(len(await self.history()), 6)

    async def test_openapi_documents_the_streaming_response(self) -> None:
        response = await self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200, response.text)
        content = response.json()["paths"]["/chat"]["post"]["responses"]["200"]["content"]
        self.assertIn("text/event-stream", content)

    async def test_conversation_crud_and_title_validation(self) -> None:
        response = await self.client.post("/conversations")
        self.assertEqual(response.status_code, 201)
        created = response.json()
        self.owned_ids.append(UUID(created["id"]))
        self.assertEqual(created["title"], "New chat")
        self.assertEqual(await self.history(created["id"]), [])
        custom = await self.create_conversation("  My project  ")
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in listed if item["id"] == custom)["title"], "My project")
        for title in ["", "  ", "x" * 121, 123]:
            self.assertEqual((await self.client.post("/conversations", json={"title": title})).status_code, 422)
        self.assertEqual((await self.client.delete(f"/conversations/{created['id']}")).status_code, 204)
        self.assertEqual((await self.client.get(f"/conversations/{created['id']}/messages")).status_code, 404)

    async def test_valid_messages(self) -> None:
        for message in ["What is a load balancer?", "  hello  ", "你好", "line one\nline two"]:
            with self.subTest(message=message):
                conversation_id = await self.create_conversation()
                response = await self.chat(message, conversation_id)
                self.assertEqual(response.status_code, 200, response.text)
                upstream = self.ollama_requests[-1]
                self.assertEqual(upstream.method, "POST")
                self.assertEqual(str(upstream.url), "http://ollama.test:11434/api/chat")
                payload = json.loads(upstream.content)
                self.assertEqual(payload["model"], "qwen3:4b")
                self.assertIs(payload["think"], True)
                self.assertIs(payload["stream"], True)
                self.assertEqual(payload["messages"][0]["role"], "system")
                self.assertEqual(payload["messages"][1:], [{"role": "user", "content": message.strip()}])
                events = self.events(response)
                self.assertEqual("".join(event["text"] for event in events if event["type"] == "content"),
                                 "A load balancer distributes traffic.")
                self.assertEqual(events[-1]["type"], "done")

    async def test_rename_persists_without_changing_history_or_other_chats(self) -> None:
        await self.chat("Saved question")
        before = await self.history()
        other = await self.create_conversation("Other chat")
        listed = (await self.client.get("/conversations")).json()
        original = next(item for item in listed if item["id"] == self.conversation_id)
        response = await self.client.patch(
            f"/conversations/{self.conversation_id}", json={"title": "  My architecture notes  "}
        )
        self.assertEqual(response.status_code, 200, response.text)
        renamed = response.json()
        self.assertEqual(renamed["title"], "My architecture notes")
        self.assertEqual(renamed["created_at"], original["created_at"])
        self.assertEqual(renamed["updated_at"], original["updated_at"])
        self.assertEqual(await self.history(), before)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fresh-client") as fresh:
            saved = (await fresh.get("/conversations")).json()
        self.assertEqual(next(item for item in saved if item["id"] == self.conversation_id)["title"], renamed["title"])
        self.assertEqual(next(item for item in saved if item["id"] == other)["title"], "Other chat")
        await self.chat("Next question")
        saved = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in saved if item["id"] == self.conversation_id)["title"], renamed["title"])

    async def test_rename_validation_and_missing_conversations(self) -> None:
        for payload in [{}, {"title": ""}, {"title": "  \n\t"}, {"title": "x" * 121},
                        {"title": None}, {"title": 123}]:
            response = await self.client.patch(f"/conversations/{self.conversation_id}", json=payload)
            self.assertEqual(response.status_code, 422, response.text)
        for conversation_id, status in [("not-a-uuid", 422), (str(uuid4()), 404)]:
            response = await self.client.patch(f"/conversations/{conversation_id}", json={"title": "A new title"})
            self.assertEqual(response.status_code, status)
        saved = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in saved if item["id"] == self.conversation_id)["title"], "New chat")

    async def test_rename_during_inference_preserves_the_reply(self) -> None:
        async def rename() -> None:
            response = await self.client.patch(
                f"/conversations/{self.conversation_id}", json={"title": "Renamed while thinking"}
            )
            self.assertEqual(response.status_code, 200, response.text)

        self.before_reply = rename
        response = await self.chat("Keep this exchange")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(await self.history()), 2)
        saved = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in saved if item["id"] == self.conversation_id)["title"], "Renamed while thinking")

    async def test_history_context_persistence_and_order(self) -> None:
        self.assertEqual((await self.chat("First question")).status_code, 200)
        self.ollama_body = b'{"message":{"content":"Second answer"}}'
        self.assertEqual((await self.chat("Second question")).status_code, 200)
        self.assertEqual(json.loads(self.ollama_requests[-1].content)["messages"][1:], [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "A load balancer distributes traffic."},
            {"role": "user", "content": "Second question"},
        ])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fresh-client") as fresh:
            history = (await fresh.get(f"/conversations/{self.conversation_id}/messages")).json()
        self.assertEqual([item["content"] for item in history], [
            "First question", "A load balancer distributes traffic.", "Second question", "Second answer"
        ])
        self.assertEqual([item["role"] for item in history], ["user", "assistant", "user", "assistant"])
        dates = [item["created_at"] for item in history]
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(len(set(dates)), 4)
        for item in history:
            UUID(item["id"])
            self.assertEqual(item["conversation_id"], self.conversation_id)

    async def test_conversations_are_isolated(self) -> None:
        other = await self.create_conversation("Another chat")
        await self.chat("Only in first")
        await self.chat("Only in second", other)
        self.assertEqual(json.loads(self.ollama_requests[-1].content)["messages"][1:], [
            {"role": "user", "content": "Only in second"}
        ])
        self.assertNotIn("Only in second", str(await self.history()))
        self.assertNotIn("Only in first", str(await self.history(other)))

    async def test_sql_characters_are_saved_as_content(self) -> None:
        text = "Robert'); DROP TABLE conversations; --"
        conversation_id = await self.create_conversation(text)
        response = await self.chat(text, conversation_id)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.history(conversation_id))[0]["content"], text)
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in listed if item["id"] == conversation_id)["title"], text)
        self.assertEqual(await self.history(), [])

    async def test_updated_order_and_automatic_title(self) -> None:
        other = await self.create_conversation("Custom title")
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(listed[0]["id"], other)
        await self.chat("A useful first question")
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(listed[0]["id"], self.conversation_id)
        self.assertEqual(listed[0]["title"], "A useful first question")
        await self.chat("Do not replace the custom title", other)
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(listed[0]["title"], "Custom title")

    async def test_cascade_deletion(self) -> None:
        await self.chat("Delete this exchange")
        self.assertEqual((await self.client.delete(f"/conversations/{self.conversation_id}")).status_code, 204)
        async with self.pool.acquire() as connection:
            count = await connection.fetchval(
                "SELECT count(*) FROM messages WHERE conversation_id = $1", UUID(self.conversation_id)
            )
        self.assertEqual(count, 0)

    async def test_invalid_messages(self) -> None:
        for message in ["", "   ", "\n\t\r ", "\u2003\u00a0", None, 123, True, [], {}]:
            with self.subTest(message=message):
                response = await self.chat(message)
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.ollama_requests, [])
        self.assertEqual(await self.history(), [])

    async def test_invalid_and_missing_conversation_ids(self) -> None:
        missing = str(uuid4())
        for value, status in [("not-a-uuid", 422), (missing, 404)]:
            self.assertEqual((await self.chat("Hello", value)).status_code, status)
            self.assertEqual((await self.client.get(f"/conversations/{value}/messages")).status_code, status)
            self.assertEqual((await self.client.delete(f"/conversations/{value}")).status_code, status)
        self.assertEqual((await self.client.post("/chat", json={"message": "Hello"})).status_code, 422)
        self.assertEqual(self.ollama_requests, [])

    async def test_configured_model(self) -> None:
        with patch.dict(os.environ, {"OLLAMA_MODEL": "another-local-model"}):
            self.assertEqual((await self.chat("Hello")).status_code, 200)
        self.assertEqual(json.loads(self.ollama_requests[-1].content)["model"], "another-local-model")

    async def test_switch_models_keeps_history_and_accepts_unloaded_model(self) -> None:
        for model in ["qwen3:4b", "deepseek-r1:8b"]:
            self.ollama_body = json.dumps({"message": {"thinking": f"Thinking with {model}", "content": f"Answer from {model}"}}).encode()
            response = await self.client.post("/chat", json={
                "conversation_id": self.conversation_id, "message": f"Question for {model}", "model": model,
                "document_ids": [],
            })
            events = self.events(response)
            self.assertEqual([event["type"] for event in events], ["thinking", "content", "done"])
            payload = json.loads(self.ollama_requests[-1].content)
            self.assertEqual(payload["model"], model)
            self.assertTrue(payload["think"])
        self.assertEqual(len(payload["messages"]), 4)
        history = await self.history()
        self.assertEqual(len(history), 4)
        self.assertNotIn("Thinking with", str(history))

    async def test_unavailable_and_embedding_models_do_not_start_generation_or_save(self) -> None:
        for model in ["not-installed", "embeddinggemma:latest"]:
            response = await self.client.post("/chat", json={
                "conversation_id": self.conversation_id, "message": "Hello", "model": model,
            })
            self.assertEqual(response.status_code, 400, response.text)
        for model in ["", "  ", 123, [], "x" * 201]:
            response = await self.client.post("/chat", json={
                "conversation_id": self.conversation_id, "message": "Hello", "model": model,
            })
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.ollama_requests, [])
        self.assertEqual(await self.history(), [])

    async def test_upstream_http_failures(self) -> None:
        self.ollama_body = b'{"error":"private upstream failure details"}'
        for status in [302, 400, 404, 429, 500, 503]:
            with self.subTest(status=status):
                self.ollama_status = status
                response = await self.chat("Hello")
                event = self.assert_stream_error(response, 502)
                self.assertEqual(event["message"], "Local model request failed. Please try again.")
                self.assertEqual(await self.history(), [])

    async def test_upstream_timeouts(self) -> None:
        for failure in [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout]:
            self.ollama_failure = failure
            response = await self.chat("Hello")
            self.assert_stream_error(response, 504)
            self.assertNotIn("private", response.text)
            self.assertEqual(await self.history(), [])

    async def test_upstream_connection_failures(self) -> None:
        for failure in [httpx.ConnectError, httpx.RemoteProtocolError]:
            self.ollama_failure = failure
            response = await self.chat("Hello")
            self.assert_stream_error(response, 503)
            self.assertNotIn("private", response.text)
            self.assertEqual(await self.history(), [])

    async def test_invalid_upstream_responses(self) -> None:
        for payload in [None, [], {}, {"message": None}, {"message": []},
                        {"message": {"content": 123}}, {"message": {"content": ""}},
                        {"message": {"content": " \n\t "}}]:
            self.ollama_body = json.dumps(payload).encode()
            response = await self.chat("Hello")
            event = self.assert_stream_error(response, 502)
            self.assertEqual(event["message"], "Local model returned an invalid response.")
            self.assertEqual(await self.history(), [])

    async def test_failure_preserves_existing_exchange(self) -> None:
        await self.chat("Saved prompt")
        before = await self.history()
        self.ollama_body = b"not JSON: private upstream failure details"
        self.assert_stream_error(await self.chat("Failed prompt"), 502)
        self.assertEqual(await self.history(), before)

    async def test_database_failure_rolls_back_both_messages(self) -> None:
        save_exchange = ConversationRepository.save_exchange

        async def invalid_exchange(repository, conversation_id, version, prompt, reply, first_message, **kwargs):
            return await save_exchange(repository, conversation_id, version, prompt, None, first_message)

        with patch.object(ConversationRepository, "save_exchange", new=invalid_exchange):
            response = await self.chat("Must roll back")
        self.assert_stream_error(response, 503)
        self.assertEqual(await self.history(), [])
        listed = (await self.client.get("/conversations")).json()
        self.assertEqual(next(item for item in listed if item["id"] == self.conversation_id)["title"], "New chat")

    async def test_concurrent_messages_do_not_save_stale_context(self) -> None:
        ready = asyncio.Event()

        async def barrier() -> None:
            if len(self.ollama_requests) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=5)

        self.before_reply = barrier
        responses = await asyncio.gather(self.chat("One"), self.chat("Two"))
        terminal = [self.events(response)[-1] for response in responses]
        self.assertEqual(sorted(event.get("status_code", 200) for event in terminal), [200, 409])
        self.assertEqual(len(await self.history()), 2)

    async def test_delete_during_inference_does_not_recreate_history(self) -> None:
        async def remove() -> None:
            response = await self.client.delete(f"/conversations/{self.conversation_id}")
            self.assertEqual(response.status_code, 204)
        self.before_reply = remove
        self.assert_stream_error(await self.chat("Deleted while waiting"), 404)
        async with self.pool.acquire() as connection:
            self.assertEqual(await connection.fetchval(
                "SELECT count(*) FROM messages WHERE conversation_id = $1", UUID(self.conversation_id)
            ), 0)

    async def test_client_lifespan(self) -> None:
        qdrant = AsyncMock()
        with patch.dict(os.environ, {
            "OLLAMA_BASE_URL": "http://localhost:12345/", "DATABASE_URL": self.test_database_url
        }), patch("app.main.create_qdrant_client", return_value=qdrant):
            async with lifespan(app):
                client = app.state.ollama_client
                pool = app.state.pool
                self.assertEqual(str(client.base_url).rstrip("/"), "http://localhost:12345")
                self.assertFalse(client.is_closed)
                self.assertFalse(pool.is_closing())
                self.assertEqual(await pool.fetchval("SELECT 1"), 1)
                self.assertIs(app.state.qdrant_client, qdrant)
                qdrant.close.assert_not_awaited()
            self.assertTrue(client.is_closed)
            self.assertTrue(pool.is_closing())
            qdrant.close.assert_awaited_once()

    async def test_missing_message_and_malformed_json(self) -> None:
        self.assertEqual((await self.client.post("/chat", json={"conversation_id": self.conversation_id})).status_code, 422)
        response = await self.client.post("/chat", content="{", headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 422)

    async def test_cors(self) -> None:
        for origin in ["http://localhost:5173", "http://127.0.0.1:5173"]:
            for method in ["GET", "POST", "PATCH", "DELETE"]:
                response = await self.client.options("/conversations", headers={
                    "Origin": origin, "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "Content-Type",
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["access-control-allow-origin"], origin)
        response = await self.client.options("/chat", headers={
            "Origin": "http://example.com", "Access-Control-Request-Method": "POST"
        })
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("access-control-allow-origin", response.headers)
        response = await self.client.post("/chat", json={"message": " "}, headers={"Origin": "http://localhost:5173"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.headers["access-control-allow-origin"], "http://localhost:5173")


if __name__ == "__main__":
    unittest.main()
