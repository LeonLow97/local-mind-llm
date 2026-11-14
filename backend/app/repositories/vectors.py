import asyncio
import json
import math
import os
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from uuid import UUID, uuid5

import httpx
from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from app.models import EmbeddedChunk, SearchResult


class VectorStoreError(Exception):
    """A vector storage failure with a safe message for callers."""


class CollectionMismatchError(VectorStoreError):
    pass


class VectorWriteError(VectorStoreError):
    def __init__(self, completed_ids: Sequence[UUID]) -> None:
        super().__init__("Vector write incomplete. Retry the same chunks to safely finish the upsert.")
        # A failed or timed-out batch may also have been applied by the server.
        self.completed_ids = tuple(completed_ids)


def create_qdrant_client() -> AsyncQdrantClient:
    url = os.getenv("QDRANT_URL", "http://localhost:6333").strip()
    if not url:
        raise ValueError("QDRANT_URL must not be empty.")
    # Pinned client/server versions avoid a synchronous compatibility probe.
    return AsyncQdrantClient(url=url, timeout=10, check_compatibility=False, trust_env=False)


@asynccontextmanager
async def _storage_errors() -> AsyncGenerator[None, None]:
    # Built-in TimeoutError is already covered by OSError.
    try:
        yield
    except (UnexpectedResponse, ResponseHandlingException, httpx.RequestError, OSError) as error:
        raise VectorStoreError("Vector storage is unavailable or the request failed. Please try again.") from error


def _document_filter(document_id: UUID) -> models.Filter:
    if not isinstance(document_id, UUID):
        raise ValueError("document_id must be a UUID.")
    return models.Filter(must=[models.FieldCondition(
        key="document_id", match=models.MatchValue(value=str(document_id))
    )])


def _validate_vector(vector: list[float]) -> None:
    try:
        if not isinstance(vector, list) or not vector:
            raise ValueError
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("Vectors must contain finite numbers and must not be empty.") from None


def _prepare_points(chunks: Sequence[EmbeddedChunk], model: str) -> list[models.PointStruct]:
    points = []
    ids: set[UUID] = set()
    dimension: int | None = None
    for item in chunks:
        chunk = item.chunk
        if not isinstance(chunk.document_id, UUID):
            raise ValueError("Each stored chunk must have a document UUID.")
        if type(chunk.chunk_index) is not int or chunk.chunk_index < 0:
            raise ValueError("chunk_index must be a non-negative integer.")
        if not isinstance(chunk.content, str) or not chunk.content.strip():
            raise ValueError("Chunk content must not be empty.")
        if not isinstance(chunk.metadata, dict):
            raise ValueError("Chunk metadata must be a JSON object.")
        try:
            metadata = json.loads(json.dumps(chunk.metadata, allow_nan=False))
        except (TypeError, ValueError) as error:
            raise ValueError("Chunk metadata must contain JSON-compatible values.") from error
        _validate_vector(item.embedding)
        if dimension is None:
            dimension = len(item.embedding)
        if len(item.embedding) != dimension:
            raise ValueError("Chunk embedding dimensions must be consistent.")
        point_id = uuid5(chunk.document_id, str(chunk.chunk_index))
        if point_id in ids:
            raise ValueError("Document chunk indices must be unique within an upsert.")
        ids.add(point_id)
        points.append(models.PointStruct(
            id=str(point_id), vector=item.embedding,
            payload={"text": chunk.content, "document_id": str(chunk.document_id),
                     "chunk_index": chunk.chunk_index, "metadata": metadata, "embedding_model": model},
        ))
    return points


class VectorRepository:
    def __init__(
        self, client: AsyncQdrantClient, collection_name: str | None = None, batch_size: int | None = None
    ) -> None:
        self.client = client
        self.collection_name = (collection_name if collection_name is not None else os.getenv(
            "QDRANT_COLLECTION", "document_embeddings"
        )).strip()
        if not self.collection_name:
            raise ValueError("QDRANT_COLLECTION must not be empty.")
        try:
            self.batch_size = int(os.getenv("QDRANT_BATCH_SIZE", "64")) if batch_size is None else batch_size
        except ValueError as error:
            raise ValueError("QDRANT_BATCH_SIZE must be a positive integer.") from error
        if type(self.batch_size) is not int or self.batch_size <= 0:
            raise ValueError("QDRANT_BATCH_SIZE must be a positive integer.")

    async def ensure_collection(self, dimension: int, model: str) -> None:
        if type(dimension) is not int or dimension <= 0:
            raise ValueError("Vector dimension must be a positive integer.")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Embedding model must not be empty.")
        async with _storage_errors():
            if not await self.client.collection_exists(self.collection_name):
                try:
                    await self.client.create_collection(
                        self.collection_name,
                        vectors_config=models.VectorParams(size=dimension, distance=models.Distance.COSINE),
                        metadata={"embedding_model": model},
                    )
                except UnexpectedResponse as error:
                    if error.status_code != 409:
                        raise
                    # Another process may have created it. Validate the winner.
            info = await self.client.get_collection(self.collection_name)
            vectors = info.config.params.vectors
            if not isinstance(vectors, models.VectorParams) or vectors.multivector_config is not None:
                raise CollectionMismatchError("Collection must contain one unnamed dense vector per chunk.")
            if vectors.size != dimension or vectors.distance != models.Distance.COSINE:
                raise CollectionMismatchError("Collection dimensions or distance do not match the embedding configuration.")
            if (info.config.metadata or {}).get("embedding_model") != model:
                raise CollectionMismatchError("Collection embedding model does not match. Use a separate collection for a different model.")
            index = info.payload_schema.get("document_id")
            if index is None:
                result = await self.client.create_payload_index(
                    self.collection_name, "document_id", field_schema=models.PayloadSchemaType.KEYWORD, wait=True
                )
                if result.status != models.UpdateStatus.COMPLETED:
                    raise VectorStoreError("Document filter index initialization is incomplete. Please retry.")
            elif index.data_type not in (models.PayloadSchemaType.KEYWORD, models.PayloadSchemaType.UUID):
                raise CollectionMismatchError("Collection document_id index must support UUID strings.")

    async def upsert(self, chunks: Sequence[EmbeddedChunk], model: str) -> list[UUID]:
        ordered = list(chunks)
        if not ordered:
            return []
        # Validate every point before any writes, including later batches.
        points = await asyncio.to_thread(_prepare_points, ordered, model)
        await self.ensure_collection(len(ordered[0].embedding), model)
        completed: list[UUID] = []
        for start in range(0, len(points), self.batch_size):
            batch = points[start:start + self.batch_size]
            try:
                async with _storage_errors():
                    # Let an accepted write finish before document cleanup deletes its points.
                    # Cancelling the HTTP request alone cannot cancel work inside Qdrant.
                    write = asyncio.create_task(self.client.upsert(self.collection_name, points=batch, wait=True))
                    try:
                        result = await asyncio.shield(write)
                    except asyncio.CancelledError:
                        await asyncio.gather(write, return_exceptions=True)
                        raise
                if result.status != models.UpdateStatus.COMPLETED:
                    raise VectorStoreError("Vector write has not completed.")
            except VectorStoreError as error:
                raise VectorWriteError(completed) from error
            completed.extend(UUID(str(point.id)) for point in batch)
        return completed

    async def search(
        self, vector: list[float], model: str, top_k: int, document_id: UUID | None = None,
        *, document_ids: list[UUID] | None = None,
    ) -> list[SearchResult]:
        _validate_vector(vector)
        if type(top_k) is not int or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if document_ids is not None:
            if document_id is not None or any(not isinstance(value, UUID) for value in document_ids):
                raise ValueError("Use either document_id or a list of document UUIDs.")
            if not document_ids:
                return []
            query_filter = models.Filter(must=[models.FieldCondition(
                key="document_id", match=models.MatchAny(any=[str(value) for value in document_ids]),
            )])
        else:
            query_filter = _document_filter(document_id) if document_id is not None else None
        await self.ensure_collection(len(vector), model)
        async with _storage_errors():
            result = await self.client.query_points(
                self.collection_name, query=vector, query_filter=query_filter,
                limit=top_k, with_payload=True, with_vectors=False,
            )
        matches = []
        try:
            for point in result.points:
                payload = point.payload or {}
                content, index = payload["text"], payload["chunk_index"]
                metadata = payload["metadata"]
                if not isinstance(content, str) or not content.strip() or type(index) is not int or index < 0:
                    raise ValueError
                if not isinstance(metadata, dict) or not math.isfinite(point.score):
                    raise ValueError
                matches.append(SearchResult(
                    chunk_id=UUID(str(point.id)), content=content, score=float(point.score),
                    document_id=UUID(payload["document_id"]), chunk_index=index, metadata=deepcopy(metadata),
                ))
        except (KeyError, ValueError, TypeError) as error:
            raise VectorStoreError("Vector search returned an invalid chunk payload.") from error
        return matches

    async def delete_document(self, document_id: UUID) -> None:
        selector = models.FilterSelector(filter=_document_filter(document_id))
        async with _storage_errors():
            if not await self.client.collection_exists(self.collection_name):
                return
            result = await self.client.delete(self.collection_name, points_selector=selector, wait=True)
            if result.status != models.UpdateStatus.COMPLETED:
                raise VectorStoreError("Document vector deletion is incomplete. Please retry.")
