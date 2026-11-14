import os
from collections.abc import Sequence
from uuid import UUID

import httpx

from app.models import SearchResult, TextChunk
from app.repositories.vectors import VectorRepository, VectorStoreError, VectorWriteError
from app.services.embeddings import (
    EmbeddingError,
    embed_chunks,
    embed_text,
    get_embedding_model_name,
)


class VectorService:
    def __init__(self, repository: VectorRepository, ollama_client: httpx.AsyncClient) -> None:
        self.repository = repository
        self.ollama_client = ollama_client

    async def store_chunks(self, chunks: Sequence[TextChunk]) -> list[UUID]:
        """Embed and upsert chunks with stable document/index UUIDs for safe retry."""
        if isinstance(chunks, (str, bytes)) or not isinstance(chunks, Sequence):
            raise TypeError("chunks must be a sequence of TextChunk records.")
        ordered = list(chunks)
        if any(not isinstance(chunk, TextChunk) or not isinstance(chunk.document_id, UUID) for chunk in ordered):
            raise ValueError("Each stored chunk must have a document UUID.")
        identities = [(chunk.document_id, chunk.chunk_index) for chunk in ordered]
        if any(type(index) is not int or index < 0 for _, index in identities):
            raise ValueError("chunk_index must be a non-negative integer.")
        if len(set(identities)) != len(identities):
            raise ValueError("Document chunk indices must be unique within an upsert.")
        model = get_embedding_model_name()
        completed: list[UUID] = []
        # Keep only one write batch of vectors in memory, rather than every vector
        # from a large document. The caller must clean up a partially failed ingest.
        for start in range(0, len(ordered), self.repository.batch_size):
            try:
                embedded = await embed_chunks(ordered[start:start + self.repository.batch_size], self.ollama_client)
                completed.extend(await self.repository.upsert(embedded, model))
            except VectorWriteError as error:
                raise VectorWriteError([*completed, *error.completed_ids]) from error
            except (EmbeddingError, VectorStoreError, TypeError, ValueError) as error:
                if completed:
                    raise VectorWriteError(completed) from error
                raise
        return completed

    async def search(
        self, query: str, *, top_k: int | None = None, document_id: UUID | None = None,
        document_ids: list[UUID] | None = None,
    ) -> list[SearchResult]:
        """Embed a query and return matching chunk payloads in similarity order."""
        if document_id is not None and not isinstance(document_id, UUID):
            raise ValueError("document_id must be a UUID.")
        if document_ids is not None:
            if document_id is not None or any(not isinstance(value, UUID) for value in document_ids):
                raise ValueError("Use either document_id or a list of document UUIDs.")
            if not document_ids:
                return []
        if top_k is None:
            try:
                top_k = int(os.getenv("QDRANT_TOP_K", "5"))
            except ValueError as error:
                raise ValueError("QDRANT_TOP_K must be a positive integer.") from error
        if type(top_k) is not int or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        model = get_embedding_model_name()
        vector = await embed_text(query, self.ollama_client)
        return await self.repository.search(vector, model, top_k, document_id, document_ids=document_ids)

    async def delete_document(self, document_id: UUID) -> None:
        await self.repository.delete_document(document_id)
