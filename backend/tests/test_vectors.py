import asyncio
import json
import os
import unittest
import warnings
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4, uuid5

import httpx
from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from app.models import EmbeddedChunk, TextChunk
from app.repositories.vectors import (
    CollectionMismatchError,
    VectorRepository,
    VectorStoreError,
    VectorWriteError,
    create_qdrant_client,
)
from app.services.chunking import chunk_text
from app.services.embeddings import EmbeddingError, embed_chunks
from app.services.vectors import VectorService


class VectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        environment = patch.dict(os.environ, {
            "OLLAMA_EMBEDDING_MODEL": "embeddinggemma", "EMBEDDING_BATCH_SIZE": "2",
            "QDRANT_BATCH_SIZE": "2", "QDRANT_TOP_K": "2",
        })
        environment.start()
        self.addCleanup(environment.stop)
        warning_filter = warnings.catch_warnings()
        warning_filter.__enter__()
        warnings.filterwarnings("ignore", message="Payload indexes have no effect in the local Qdrant.*")
        self.addCleanup(warning_filter.__exit__, None, None, None)
        url = os.getenv("TEST_QDRANT_URL")
        self.client = (
            AsyncQdrantClient(url=url, check_compatibility=False, trust_env=False)
            if url else AsyncQdrantClient(":memory:")
        )
        self.collection = f"test_vectors_{uuid4().hex}"
        self.repository = VectorRepository(self.client, self.collection)
        self.model = "embeddinggemma"
        self.document_id = uuid4()
        self.requests: list[dict] = []
        self.vectors = {
            "Load balancers distribute requests across servers.": [1.0, 0.05, 0.0],
            "Traffic is spread across healthy application servers.": [1.0, 0.1, 0.0],
            "Bananas grow in tropical climates.": [0.0, 1.0, 0.0],
            "How is network traffic balanced?": [1.0, 0.0, 0.0],
        }

        async def embed(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/embed")
            body = json.loads(request.content)
            self.requests.append(body)
            return httpx.Response(200, json={"embeddings": [self.vectors[text] for text in body["input"]]})

        self.ollama = httpx.AsyncClient(transport=httpx.MockTransport(embed), base_url="http://ollama.test")
        self.service = VectorService(self.repository, self.ollama)

    async def asyncTearDown(self) -> None:
        try:
            if await self.client.collection_exists(self.collection):
                await self.client.delete_collection(self.collection)
        finally:
            await self.client.close()
            await self.ollama.aclose()

    def chunks(self) -> list[TextChunk]:
        # The real chunker supplies document order and source metadata.
        return chunk_text(
            "\n\n".join(list(self.vectors)[:3]), chunk_size=65, chunk_overlap=0,
            document_id=self.document_id, metadata={"filename": "architecture.txt", "page": 1},
        )

    def embedded(self, count: int = 3) -> list[EmbeddedChunk]:
        return [EmbeddedChunk(chunk, self.vectors[chunk.content]) for chunk in self.chunks()[:count]]

    async def count(self) -> int:
        return (await self.client.count(self.collection, exact=True)).count

    async def test_collection_initialization_is_idempotent_and_preserves_points(self) -> None:
        await self.repository.upsert(self.embedded(1), self.model)
        await self.repository.ensure_collection(3, self.model)
        info = await self.client.get_collection(self.collection)
        self.assertEqual(info.config.params.vectors.size, 3)
        self.assertEqual(info.config.params.vectors.distance, models.Distance.COSINE)
        self.assertEqual(info.config.metadata, {"embedding_model": self.model})
        self.assertEqual(await self.count(), 1)

    async def test_cancelled_write_finishes_before_document_cleanup(self) -> None:
        started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original = self.client.upsert

        async def delayed(*args, **kwargs):
            started.set()
            await release.wait()
            result = await original(*args, **kwargs)
            finished.set()
            return result

        with patch.object(self.client, 'upsert', side_effect=delayed):
            task = asyncio.create_task(self.repository.upsert(self.embedded(1), self.model))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(finished.is_set())
        await self.repository.delete_document(self.document_id)
        self.assertEqual(await self.count(), 0)

    async def test_ingestion_embeds_and_writes_bounded_batches(self) -> None:
        chunks = [TextChunk(self.chunks()[0].content, index, self.document_id) for index in range(5)]
        with patch('app.services.vectors.embed_chunks', wraps=embed_chunks) as embed:
            ids = await self.service.store_chunks(chunks)
        self.assertEqual([len(call.args[0]) for call in embed.call_args_list], [2, 2, 1])
        self.assertEqual(len(ids), 5)
        self.assertEqual(await self.count(), 5)

    async def test_later_embedding_failure_reports_already_written_points(self) -> None:
        calls = 0

        async def fail_later(chunks, client):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise EmbeddingError(503, 'Embedding unavailable')
            return await embed_chunks(chunks, client)

        with patch('app.services.vectors.embed_chunks', side_effect=fail_later):
            with self.assertRaises(VectorWriteError) as failure:
                await self.service.store_chunks(self.chunks())
        self.assertEqual(len(failure.exception.completed_ids), 2)
        self.assertEqual(await self.count(), 2)
        await self.repository.delete_document(self.document_id)
        self.assertEqual(await self.count(), 0)

    async def test_incompatible_collections_are_never_recreated(self) -> None:
        await self.repository.upsert(self.embedded(1), self.model)
        for dimension, model in [(2, self.model), (3, "different-model")]:
            with self.subTest(dimension=dimension, model=model), self.assertRaises(CollectionMismatchError):
                await self.repository.ensure_collection(dimension, model)
            self.assertEqual(await self.count(), 1)

    async def test_wrong_distance_and_unidentified_model_are_rejected(self) -> None:
        await self.client.create_collection(
            self.collection, vectors_config=models.VectorParams(size=3, distance=models.Distance.DOT),
            metadata={"embedding_model": self.model},
        )
        with self.assertRaises(CollectionMismatchError):
            await self.repository.ensure_collection(3, self.model)
        # Only this test's disposable collection is replaced to cover missing provenance.
        await self.client.delete_collection(self.collection)
        await self.client.create_collection(
            self.collection, vectors_config=models.VectorParams(size=3, distance=models.Distance.COSINE),
        )
        with self.assertRaises(CollectionMismatchError):
            await self.repository.ensure_collection(3, self.model)

    async def test_batches_preserve_vectors_payloads_and_stable_ids(self) -> None:
        with patch.object(self.client, "upsert", wraps=self.client.upsert) as write:
            ids = await self.repository.upsert(self.embedded(), self.model)
        self.assertEqual([len(call.kwargs["points"]) for call in write.call_args_list], [2, 1])
        self.assertTrue(all(call.kwargs["wait"] for call in write.call_args_list))
        self.assertEqual(ids, [uuid5(self.document_id, str(i)) for i in range(3)])
        points = await self.client.retrieve(self.collection, ids=[str(value) for value in ids], with_vectors=True)
        points_by_id = {UUID(str(point.id)): point for point in points}
        for index, chunk_id in enumerate(ids):
            point = points_by_id[chunk_id]
            chunk = self.chunks()[index]
            self.assertEqual(point.payload, {
                "text": chunk.content, "document_id": str(self.document_id), "chunk_index": index,
                "metadata": chunk.metadata, "embedding_model": self.model,
            })
            # Qdrant normalizes stored vectors for cosine similarity.
            vector = self.embedded()[index].embedding
            norm = sum(value ** 2 for value in vector) ** 0.5
            for actual, expected in zip(point.vector, vector, strict=True):
                self.assertAlmostEqual(actual, expected / norm, places=5)
        self.assertEqual(await self.repository.upsert(self.embedded(), self.model), ids)
        self.assertEqual(await self.count(), 3)

    async def test_related_chunks_are_ranked_first_using_query_embedding(self) -> None:
        await self.service.store_chunks(self.chunks())
        matches = await self.service.search("How is network traffic balanced?")
        self.assertEqual([match.content for match in matches], list(self.vectors)[:2])
        self.assertGreater(matches[0].score, matches[1].score)
        self.assertEqual(matches[0].metadata["filename"], "architecture.txt")
        self.assertEqual(matches[0].document_id, self.document_id)
        self.assertEqual(matches[0].chunk_index, 0)
        self.assertEqual([len(body["input"]) for body in self.requests], [2, 1, 1])
        self.assertTrue(all(body["model"] == self.model for body in self.requests))
        self.assertTrue(all(body["truncate"] is False for body in self.requests))
        self.assertEqual(len(await self.service.search("How is network traffic balanced?", top_k=1)), 1)

    async def test_document_filter_isolates_search_results(self) -> None:
        await self.service.store_chunks(self.chunks())
        other_id = uuid4()
        await self.service.store_chunks([TextChunk(list(self.vectors)[0], 0, other_id, {"filename": "other.txt"})])
        matches = await self.service.search("How is network traffic balanced?", document_id=other_id)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].document_id, other_id)
        self.assertEqual(matches[0].metadata, {"filename": "other.txt"})
        self.assertEqual(await self.service.search("How is network traffic balanced?", document_id=uuid4()), [])

    async def test_deletion_only_removes_the_requested_document(self) -> None:
        await self.repository.upsert(self.embedded(), self.model)
        other_id = uuid4()
        other = EmbeddedChunk(TextChunk("Other document", 0, other_id), [0.0, 1.0, 0.0])
        await self.repository.upsert([other], self.model)
        await self.service.delete_document(self.document_id)
        self.assertEqual(await self.count(), 1)
        matches = await self.repository.search([1.0, 0.0, 0.0], self.model, 10)
        self.assertEqual([match.document_id for match in matches], [other_id])
        await self.service.delete_document(self.document_id)
        self.assertEqual(await self.count(), 1)

    async def test_deleting_from_missing_collection_is_idempotent(self) -> None:
        await self.service.delete_document(self.document_id)
        self.assertFalse(await self.client.collection_exists(self.collection))

    async def test_failed_batch_reports_confirmed_writes_and_retry_is_safe(self) -> None:
        original = self.client.upsert
        calls = 0

        async def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ResponseHandlingException(httpx.ConnectError("private connection details"))
            return await original(*args, **kwargs)

        with patch.object(self.client, "upsert", side_effect=fail_second):
            with self.assertRaises(VectorWriteError) as failure:
                await self.repository.upsert(self.embedded(), self.model)
        self.assertEqual(failure.exception.completed_ids, tuple(uuid5(self.document_id, str(i)) for i in range(2)))
        self.assertNotIn("private", str(failure.exception))
        self.assertEqual(await self.count(), 2)
        await self.repository.upsert(self.embedded(), self.model)
        self.assertEqual(await self.count(), 3)

    async def test_acknowledged_but_incomplete_writes_are_reported(self) -> None:
        await self.repository.ensure_collection(3, self.model)
        with patch.object(self.client, "upsert", return_value=models.UpdateResult(
            operation_id=1, status=models.UpdateStatus.ACKNOWLEDGED,
        )), self.assertRaises(VectorWriteError) as failure:
            await self.repository.upsert(self.embedded(), self.model)
        self.assertEqual(failure.exception.completed_ids, ())

    async def test_all_points_are_validated_before_first_write(self) -> None:
        examples = [
            EmbeddedChunk(TextChunk("bad", 3, self.document_id), [1.0]),
            EmbeddedChunk(TextChunk("bad", -1, self.document_id), [1.0, 0.0, 0.0]),
            EmbeddedChunk(TextChunk("bad", 3, None), [1.0, 0.0, 0.0]),
            EmbeddedChunk(TextChunk("bad", 3, self.document_id), [float("nan"), 0.0, 0.0]),
            EmbeddedChunk(TextChunk("bad", 3, self.document_id, {"bad": object()}), [1.0, 0.0, 0.0]),
            self.embedded(1)[0],
        ]
        for invalid in examples:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                await self.repository.upsert([*self.embedded(), invalid], self.model)
        self.assertFalse(await self.client.collection_exists(self.collection))

    async def test_storage_connection_and_server_failures_are_safe(self) -> None:
        errors = [
            httpx.ConnectError("private details"), httpx.ReadTimeout("private details"),
            UnexpectedResponse(500, "private details", b"private body", {}),
            ResponseHandlingException(httpx.ConnectError("private details")),
            TimeoutError("private details"),
        ]
        for error in errors:
            with self.subTest(error=type(error)), patch.object(self.client, "collection_exists", side_effect=error):
                with self.assertRaises(VectorStoreError) as failure:
                    await self.repository.ensure_collection(3, self.model)
                self.assertNotIn("private", str(failure.exception))

    async def test_query_and_deletion_failures_propagate(self) -> None:
        await self.repository.ensure_collection(3, self.model)
        for method in ["query_points", "delete"]:
            with self.subTest(method=method), patch.object(self.client, method, side_effect=httpx.ConnectError("secret")):
                with self.assertRaises(VectorStoreError):
                    if method == "query_points":
                        await self.repository.search([1.0, 0.0, 0.0], self.model, 2)
                    else:
                        await self.repository.delete_document(self.document_id)

    async def test_concurrent_collection_creator_is_validated(self) -> None:
        await self.repository.ensure_collection(3, self.model)
        with patch.object(self.client, "collection_exists", return_value=False), patch.object(
            self.client, "create_collection", side_effect=UnexpectedResponse(409, "Conflict", b"exists", {})
        ):
            await self.repository.ensure_collection(3, self.model)
            with self.assertRaises(CollectionMismatchError):
                await self.repository.ensure_collection(4, self.model)

    async def test_embedding_failure_leaves_storage_unchanged(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(503)), base_url="http://ollama.test"
        ) as ollama:
            with self.assertRaises(EmbeddingError):
                await VectorService(self.repository, ollama).store_chunks(self.chunks())
        self.assertFalse(await self.client.collection_exists(self.collection))

    async def test_empty_chunks_do_not_contact_ollama_or_qdrant(self) -> None:
        self.assertEqual(await self.service.store_chunks([]), [])
        self.assertEqual(self.requests, [])
        self.assertFalse(await self.client.collection_exists(self.collection))

    async def test_invalid_configuration_and_document_filters(self) -> None:
        for value in ["", "0", "-1", "bad"]:
            with self.subTest(value=value), patch.dict(os.environ, {"QDRANT_TOP_K": value}):
                with self.assertRaises(ValueError):
                    await self.service.search("query")
        for value in [0, -1, True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                await self.service.search("query", top_k=value)
        for value in [None, "", "not-a-uuid"]:
            with self.subTest(document=value), self.assertRaises(ValueError):
                await self.service.delete_document(value)
        with self.assertRaises(ValueError):
            await self.service.search("query", document_id="not-a-uuid")
        with self.assertRaises(ValueError):
            await self.service.store_chunks([TextChunk("text", 0)])
        for value in ["", "0", "-1", "bad"]:
            with self.subTest(batch_size=value), patch.dict(os.environ, {"QDRANT_BATCH_SIZE": value}):
                with self.assertRaises(ValueError):
                    VectorRepository(self.client)
        with self.assertRaises(ValueError):
            VectorRepository(self.client, collection_name=" ")
        self.assertEqual(self.requests, [])

    async def test_invalid_search_payload_is_reported(self) -> None:
        await self.repository.ensure_collection(3, self.model)
        await self.client.upsert(self.collection, points=[models.PointStruct(
            id=str(uuid4()), vector=[1.0, 0.0, 0.0], payload={"text": "missing document"},
        )], wait=True)
        with self.assertRaises(VectorStoreError):
            await self.repository.search([1.0, 0.0, 0.0], self.model, 1)

    async def test_client_configuration_does_not_contact_server(self) -> None:
        with patch.dict(os.environ, {"QDRANT_URL": "http://qdrant.test:6333"}):
            client = create_qdrant_client()
            self.assertEqual(client.init_options["url"], "http://qdrant.test:6333")
            await client.close()
        with patch.dict(os.environ, {"QDRANT_URL": " "}), self.assertRaises(ValueError):
            create_qdrant_client()
