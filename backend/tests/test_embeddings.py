import asyncio
import json
import os
import unittest
from collections.abc import Awaitable, Callable
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.models import TextChunk
from app.services.chunking import chunk_text
from app.services.embeddings import EmbeddingError, embed_chunks, embed_text, embed_texts


DEFAULT_RESPONSE = object()


class EmbeddingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        environment = patch.dict(os.environ, {
            "OLLAMA_EMBEDDING_MODEL": "embeddinggemma", "EMBEDDING_BATCH_SIZE": "2",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.requests: list[httpx.Request] = []
        self.vectors: dict[str, list[float]] = {}
        self.payload: object = DEFAULT_RESPONSE
        self.raw_body: bytes | None = None
        self.status = 200
        self.failure: type[httpx.RequestError] | None = None
        self.handler: Callable[[httpx.Request], Awaitable[httpx.Response]] | None = None

        async def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if self.handler is not None:
                return await self.handler(request)
            if self.failure is not None:
                raise self.failure("private upstream details", request=request)
            inputs = json.loads(request.content)["input"]
            payload = self.payload if self.payload is not DEFAULT_RESPONSE else {
                "embeddings": [self.vectors.get(text, [0.25, -0.5, 0.0]) for text in inputs]
            }
            body = self.raw_body if self.raw_body is not None else json.dumps(payload).encode()
            return httpx.Response(self.status, content=body, headers={"Content-Type": "application/json"})

        self.client = httpx.AsyncClient(
            transport=httpx.MockTransport(handle), base_url="http://ollama.test:11434"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_single_text_returns_one_float_vector(self) -> None:
        self.payload = {"embeddings": [[1, -0.5, 0]]}
        text = "  Hello, 你好\n"
        vector = await embed_text(text, self.client)
        self.assertEqual(vector, [1.0, -0.5, 0.0])
        self.assertTrue(all(type(value) is float for value in vector))
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), "http://ollama.test:11434/api/embed")
        self.assertEqual(json.loads(request.content), {
            "model": "embeddinggemma", "input": [text], "truncate": False,
        })
        self.assertFalse(self.client.is_closed)

    async def test_multiple_texts_use_ordered_batches(self) -> None:
        texts = ["first", "second", "third", "fourth", "fifth"]
        self.vectors = {text: [float(index), 1.0, -1.0] for index, text in enumerate(texts)}
        vectors = await embed_texts(texts, self.client)
        self.assertEqual(vectors, [self.vectors[text] for text in texts])
        self.assertEqual([json.loads(request.content)["input"] for request in self.requests], [
            ["first", "second"], ["third", "fourth"], ["fifth"],
        ])
        self.assertEqual({len(vector) for vector in vectors}, {3})

    async def test_default_model_and_batch_size(self) -> None:
        os.environ.pop("OLLAMA_EMBEDDING_MODEL")
        os.environ.pop("EMBEDDING_BATCH_SIZE")
        texts = [f"text {index}" for index in range(33)]
        self.assertEqual(len(await embed_texts(texts, self.client)), 33)
        bodies = [json.loads(request.content) for request in self.requests]
        self.assertEqual([len(body["input"]) for body in bodies], [32, 1])
        self.assertTrue(all(body["model"] == "embeddinggemma" for body in bodies))

    async def test_model_name_is_configurable(self) -> None:
        os.environ["OLLAMA_EMBEDDING_MODEL"] = "  another-embedding-model:latest  "
        await embed_text("Hello", self.client)
        self.assertEqual(json.loads(self.requests[0].content)["model"], "another-embedding-model:latest")

    async def test_empty_collections_make_no_requests(self) -> None:
        self.assertEqual(await embed_texts([], self.client), [])
        self.assertEqual(await embed_chunks([], self.client), [])
        self.assertEqual(self.requests, [])

    async def test_chunking_results_keep_their_vectors_and_metadata(self) -> None:
        document_id = uuid4()
        chunks = chunk_text(
            "abcdefghijklmnopqrstuvwxyz", chunk_size=10, chunk_overlap=3,
            document_id=document_id, metadata={"source": "notes.txt", "page": 2},
        )
        self.vectors = {chunk.content: [float(index), 0.5, -0.5] for index, chunk in enumerate(chunks)}
        embedded = await embed_chunks(chunks, self.client)
        self.assertEqual(len(embedded), len(chunks))
        for index, item in enumerate(embedded):
            self.assertIs(item.chunk, chunks[index])
            self.assertEqual(item.chunk.document_id, document_id)
            self.assertEqual(item.chunk.chunk_index, index)
            self.assertEqual(item.chunk.metadata, {"source": "notes.txt", "page": 2})
            self.assertEqual(item.embedding, self.vectors[item.chunk.content])
        self.assertEqual([len(json.loads(request.content)["input"]) for request in self.requests], [2, 2])

    async def test_chunk_input_order_is_preserved_without_sorting_indices(self) -> None:
        chunks = [TextChunk("later", 9), TextChunk("earlier", 2), TextChunk("middle", 5)]
        self.vectors = {chunk.content: [float(chunk.chunk_index)] for chunk in chunks}
        embedded = await embed_chunks(chunks, self.client)
        self.assertEqual([item.chunk.chunk_index for item in embedded], [9, 2, 5])
        self.assertEqual([item.embedding for item in embedded], [[9.0], [2.0], [5.0]])

    async def test_mutating_the_input_list_during_a_request_does_not_reorder_batches(self) -> None:
        texts = ["first", "second", "third"]

        async def mutate(request: httpx.Request) -> httpx.Response:
            texts.reverse()
            inputs = json.loads(request.content)["input"]
            return httpx.Response(200, json={"embeddings": [[1.0, 2.0] for _ in inputs]})

        self.handler = mutate
        await embed_texts(texts, self.client)
        self.assertEqual([json.loads(request.content)["input"] for request in self.requests], [
            ["first", "second"], ["third"],
        ])

    async def test_invalid_texts_are_rejected_before_any_request(self) -> None:
        for text in [None, 123, True, b"text", [], {}]:
            with self.subTest(text=text), self.assertRaises(TypeError):
                await embed_text(text, self.client)
        for text in ["", " \n\t ", "\u2003\u00a0"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                await embed_text(text, self.client)
        os.environ["EMBEDDING_BATCH_SIZE"] = "1"
        with self.assertRaises(ValueError):
            await embed_texts(["valid first input", " "], self.client)
        self.assertEqual(self.requests, [])

    async def test_invalid_collections_are_rejected(self) -> None:
        for texts in [None, "text", b"text", {"text": "value"}, 123]:
            with self.subTest(texts=texts), self.assertRaises(TypeError):
                await embed_texts(texts, self.client)
        self.assertEqual(self.requests, [])

    async def test_invalid_chunks_are_rejected_before_any_request(self) -> None:
        for chunks in [None, "text", ["not a chunk"], [TextChunk("valid", 0), None]]:
            with self.subTest(chunks=chunks), self.assertRaises(TypeError):
                await embed_chunks(chunks, self.client)
        with self.assertRaises(ValueError):
            await embed_chunks([TextChunk(" ", 0)], self.client)
        self.assertEqual(self.requests, [])

    async def test_invalid_environment_configuration_is_rejected(self) -> None:
        for size in ["0", "-1", "1.5", "abc", "", "true"]:
            with self.subTest(size=size), patch.dict(os.environ, {"EMBEDDING_BATCH_SIZE": size}):
                with self.assertRaisesRegex(ValueError, "EMBEDDING_BATCH_SIZE"):
                    await embed_text("text", self.client)
        for model in ["", " \n\t"]:
            with self.subTest(model=model), patch.dict(os.environ, {"OLLAMA_EMBEDDING_MODEL": model}):
                with self.assertRaisesRegex(ValueError, "OLLAMA_EMBEDDING_MODEL"):
                    await embed_text("text", self.client)
        self.assertEqual(self.requests, [])

    async def test_invalid_response_shapes_and_counts_are_rejected(self) -> None:
        for payload in [None, [], {}, {"error": "private server details"},
                        {"embeddings": None}, {"embeddings": []}, {"embeddings": "vector"},
                        {"embeddings": [[1.0], [2.0]]}, {"embeddings": [None]},
                        {"embeddings": [[]]}, {"embeddings": [{"value": 1.0}]}]:
            with self.subTest(payload=payload):
                self.payload = payload
                with self.assertRaises(EmbeddingError) as caught:
                    await embed_text("text", self.client)
                self.assertEqual(caught.exception.status_code, 502)
                self.assertNotIn("private", str(caught.exception))
        self.raw_body = b"not JSON with private details"
        with self.assertRaisesRegex(EmbeddingError, "invalid response"):
            await embed_text("text", self.client)

    async def test_non_numeric_and_non_finite_values_are_rejected(self) -> None:
        for value in [True, False, None, "0.5", [], {}, float("nan"), float("inf"), -float("inf"), 10 ** 400]:
            with self.subTest(value=value):
                self.payload = {"embeddings": [[0.5, value]]}
                with self.assertRaisesRegex(EmbeddingError, "invalid response"):
                    await embed_text("text", self.client)

    async def test_inconsistent_dimensions_within_a_batch_are_rejected(self) -> None:
        self.payload = {"embeddings": [[1.0, 2.0], [3.0]]}
        with self.assertRaisesRegex(EmbeddingError, "invalid response"):
            await embed_texts(["first", "second"], self.client)

    async def test_inconsistent_dimensions_across_batches_stop_the_operation(self) -> None:
        os.environ["EMBEDDING_BATCH_SIZE"] = "1"

        async def dimensions(request: httpx.Request) -> httpx.Response:
            vector = [1.0, 2.0] if len(self.requests) == 1 else [1.0, 2.0, 3.0]
            return httpx.Response(200, json={"embeddings": [vector]})

        self.handler = dimensions
        with self.assertRaisesRegex(EmbeddingError, "invalid response"):
            await embed_texts(["first", "second", "third"], self.client)
        self.assertEqual(len(self.requests), 2)

    async def test_upstream_http_errors_are_safe(self) -> None:
        self.payload = {"error": "private server details"}
        for status in [302, 400, 404, 422, 429, 500, 503]:
            with self.subTest(status=status):
                self.status = status
                with self.assertRaises(EmbeddingError) as caught:
                    await embed_text("text", self.client)
                self.assertEqual(caught.exception.status_code, 502)
                self.assertNotIn("private", str(caught.exception))

    async def test_timeouts_are_safe(self) -> None:
        for failure in [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout]:
            with self.subTest(failure=failure):
                self.failure = failure
                with self.assertRaises(EmbeddingError) as caught:
                    await embed_text("text", self.client)
                self.assertEqual(caught.exception.status_code, 504)
                self.assertNotIn("private", str(caught.exception))

    async def test_connection_failures_are_safe(self) -> None:
        for failure in [httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError]:
            with self.subTest(failure=failure):
                self.failure = failure
                with self.assertRaises(EmbeddingError) as caught:
                    await embed_text("text", self.client)
                self.assertEqual(caught.exception.status_code, 503)
                self.assertNotIn("private", str(caught.exception))

    async def test_a_failed_batch_stops_later_requests(self) -> None:
        os.environ["EMBEDDING_BATCH_SIZE"] = "1"

        async def fail(request: httpx.Request) -> httpx.Response:
            if len(self.requests) == 2:
                return httpx.Response(500, json={"error": "private failure"})
            return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})

        self.handler = fail
        with self.assertRaises(EmbeddingError):
            await embed_texts(["first", "second", "third"], self.client)
        self.assertEqual(len(self.requests), 2)

    async def test_independent_embedding_requests_can_run_concurrently(self) -> None:
        ready = asyncio.Event()

        async def barrier(request: httpx.Request) -> httpx.Response:
            if len(self.requests) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), 1)
            return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})

        self.handler = barrier
        vectors = await asyncio.wait_for(asyncio.gather(
            embed_text("first", self.client), embed_text("second", self.client)
        ), 2)
        self.assertEqual(vectors, [[1.0, 2.0], [1.0, 2.0]])

    async def test_cancellation_propagates_and_leaves_shared_client_usable(self) -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def wait(request: httpx.Request) -> httpx.Response:
            started.set()
            try:
                await asyncio.Event().wait()
                return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})
            finally:
                cancelled.set()

        self.handler = wait
        task = asyncio.create_task(embed_text("text", self.client))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(cancelled.is_set())
        self.assertFalse(self.client.is_closed)
        self.handler = None
        self.assertEqual(await embed_text("next", self.client), [0.25, -0.5, 0.0])

    async def test_requests_follow_the_supplied_clients_base_url(self) -> None:
        requests: list[httpx.Request] = []

        async def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"embeddings": [[1.0]]})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle), base_url="http://other-ollama:11555/prefix/"
        ) as client:
            self.assertEqual(await embed_text("text", client), [1.0])
        self.assertEqual(str(requests[0].url), "http://other-ollama:11555/prefix/api/embed")
