import asyncio
import json
from contextlib import suppress
from unittest.mock import patch

import httpx
from starlette.requests import ClientDisconnect
from test_chat import ChatTestCase

from app.main import app


class ControlledOllamaStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes | Exception | None] = asyncio.Queue()
        self.started = asyncio.Event()
        self.closed = asyncio.Event()

    async def __aiter__(self):
        self.started.set()
        while True:
            chunk = await self.queue.get()
            if chunk is None:
                return
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    async def aclose(self) -> None:
        self.closed.set()

    def packet(self, value: dict, fragment: int | None = None) -> None:
        raw = json.dumps(value, ensure_ascii=False).encode() + b"\n"
        step = fragment or len(raw)
        for offset in range(0, len(raw), step):
            self.queue.put_nowait(raw[offset:offset + step])


class StreamingTests(ChatTestCase):
    async def start_stream(self, spec: str = "2.4", fail_send: bool = False, wait_for_generation: bool = True, model: str = "qwen3:4b"):
        upstream = ControlledOllamaStream()
        self.ollama_stream = upstream
        incoming: asyncio.Queue[dict] = asyncio.Queue()
        outgoing: asyncio.Queue[dict] = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": json.dumps({
            "conversation_id": self.conversation_id, "message": "Explain this", "model": model,
        }).encode(), "more_body": False})

        async def receive():
            return await incoming.get()

        async def send(message):
            if fail_send and b"event: content" in message.get("body", b""):
                raise OSError("downstream disconnected")
            await outgoing.put(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": spec},
            "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/chat", "raw_path": b"/chat", "query_string": b"",
            "headers": [(b"content-type", b"application/json"), (b"accept", b"text/event-stream")],
            "client": ("127.0.0.1", 12345), "server": ("testserver", 80), "root_path": "",
        }
        task = asyncio.create_task(app(scope, receive, send))

        async def cleanup():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.addAsyncCleanup(cleanup)
        start = await asyncio.wait_for(outgoing.get(), 2)
        self.assertEqual(start["type"], "http.response.start")
        self.assertEqual(start["status"], 200)
        headers = dict(start["headers"])
        self.assertIn(b"text/event-stream", headers[b"content-type"])
        self.assertEqual(headers[b"x-accel-buffering"], b"no")
        if wait_for_generation:
            await asyncio.wait_for(upstream.started.wait(), 2)
        return upstream, incoming, outgoing, task

    async def next_event(self, outgoing: asyncio.Queue[dict]) -> dict:
        while True:
            message = await asyncio.wait_for(outgoing.get(), 2)
            body = message.get("body", b"").decode()
            for line in body.splitlines():
                if line.startswith("data: "):
                    return json.loads(line[6:])
            self.assertTrue(message.get("more_body"), "Stream ended before the expected event")

    async def test_thinking_and_answer_arrive_before_completion_and_only_answer_is_saved(self) -> None:
        upstream, _, outgoing, task = await self.start_stream()
        thinking = "你好\n\nevent: done"
        upstream.packet({"message": {"thinking": thinking}, "done": False}, fragment=3)
        self.assertEqual(await self.next_event(outgoing), {"type": "thinking", "text": thinking})
        self.assertEqual(await self.history(), [])
        self.assertEqual(self.pool.get_size(), self.pool.get_idle_size())
        upstream.packet({"message": {"content": "A **load"}, "done": False})
        self.assertEqual(await self.next_event(outgoing), {"type": "content", "text": "A **load"})
        self.assertFalse(task.done())
        self.assertEqual(await self.history(), [])
        upstream.packet({"message": {"content": " balancer**."}, "done": True})
        self.assertEqual((await self.next_event(outgoing))["text"], " balancer**.")
        done = await self.next_event(outgoing)
        self.assertEqual(done["type"], "done")
        await asyncio.wait_for(task, 2)
        self.assertTrue(upstream.closed.is_set())
        history = await self.history()
        self.assertEqual([item["content"] for item in history], ["Explain this", "A **load balancer**."])
        self.assertEqual(history[-1]["id"], done["assistant_message_id"])
        self.assertNotIn(thinking, json.dumps(history))
        self.ollama_stream = None
        response = await self.chat("Next question")
        self.assertEqual(self.events(response)[-1]["type"], "done")
        context = json.loads(self.ollama_requests[-1].content)["messages"]
        self.assertEqual(context[1:], [
            {"role": "user", "content": "Explain this"},
            {"role": "assistant", "content": "A **load balancer**."},
            {"role": "user", "content": "Next question"},
        ])

    async def test_disconnect_cancels_retrieval_before_generation(self) -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def retrieve(*args):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        with patch.object(self.retriever, 'retrieve', side_effect=retrieve):
            _, incoming, _, task = await self.start_stream(wait_for_generation=False)
            await asyncio.wait_for(started.wait(), 2)
            incoming.put_nowait({'type': 'http.disconnect'})
            await asyncio.wait_for(task, 2)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.ollama_requests, [])
        self.assertEqual(await self.history(), [])

    async def test_incomplete_upstream_does_not_save_partial_messages(self) -> None:
        upstream, _, outgoing, task = await self.start_stream()
        upstream.packet({"message": {"content": "Partial answer"}, "done": False})
        self.assertEqual((await self.next_event(outgoing))["type"], "content")
        upstream.queue.put_nowait(None)
        event = await self.next_event(outgoing)
        self.assertEqual(event["type"], "error")
        self.assertEqual(event["status_code"], 502)
        await asyncio.wait_for(task, 2)
        self.assertEqual(await self.history(), [])
        self.assertTrue(upstream.closed.is_set())

    async def test_upstream_error_after_partial_output_is_safe(self) -> None:
        upstream, _, outgoing, task = await self.start_stream()
        upstream.packet({"message": {"thinking": "A thought", "content": "A fragment"}, "done": False})
        self.assertEqual((await self.next_event(outgoing))["type"], "thinking")
        self.assertEqual((await self.next_event(outgoing))["type"], "content")
        upstream.packet({"error": "private model file path"})
        event = await self.next_event(outgoing)
        self.assertEqual(event["type"], "error")
        self.assertNotIn("private", event["message"])
        await asyncio.wait_for(task, 2)
        self.assertEqual(await self.history(), [])
        self.assertTrue(upstream.closed.is_set())

    async def test_thinking_only_completion_is_not_saved_as_an_answer(self) -> None:
        upstream, _, outgoing, task = await self.start_stream()
        upstream.packet({"message": {"thinking": "Only thinking"}, "done": True})
        self.assertEqual((await self.next_event(outgoing))["type"], "thinking")
        self.assertEqual((await self.next_event(outgoing))["type"], "error")
        await asyncio.wait_for(task, 2)
        self.assertEqual(await self.history(), [])

    async def test_disconnect_closes_idle_upstream_on_current_asgi(self) -> None:
        upstream, incoming, _, task = await self.start_stream(model="deepseek-r1:8b")
        incoming.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        self.assertTrue(upstream.closed.is_set())
        self.assertEqual(await self.history(), [])
        self.assertEqual(self.pool.get_size(), self.pool.get_idle_size())

    async def test_disconnect_closes_idle_upstream_on_older_asgi(self) -> None:
        upstream, incoming, _, task = await self.start_stream(spec="2.3")
        incoming.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        self.assertTrue(upstream.closed.is_set())
        self.assertEqual(await self.history(), [])

    async def test_cancel_after_partial_content_closes_upstream_without_saving(self) -> None:
        upstream, incoming, outgoing, task = await self.start_stream()
        upstream.packet({"message": {"content": "Partial"}, "done": False})
        await self.next_event(outgoing)
        incoming.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        self.assertTrue(upstream.closed.is_set())
        self.assertEqual(await self.history(), [])

    async def test_failed_downstream_send_closes_suspended_iterator(self) -> None:
        upstream, _, _, task = await self.start_stream(fail_send=True)
        upstream.packet({"message": {"content": "Partial"}, "done": False})
        with self.assertRaises(ClientDisconnect):
            await asyncio.wait_for(task, 2)
        self.assertTrue(upstream.closed.is_set())
        self.assertEqual(await self.history(), [])

    async def test_request_task_cancellation_closes_upstream(self) -> None:
        upstream, _, _, task = await self.start_stream()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        self.assertTrue(upstream.closed.is_set())
        self.assertEqual(await self.history(), [])

    async def test_disconnect_before_persistence_does_not_emit_done(self) -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def save_exchange(*args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        with patch("app.repositories.conversations.ConversationRepository.save_exchange", new=save_exchange):
            upstream, incoming, outgoing, task = await self.start_stream()
            upstream.packet({"message": {"content": "Complete text"}, "done": True})
            self.assertEqual((await self.next_event(outgoing))["type"], "content")
            await asyncio.wait_for(started.wait(), 2)
            incoming.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(task, 2)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(await self.history(), [])
