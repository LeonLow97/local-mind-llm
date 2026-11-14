import os
from collections.abc import Sequence
from uuid import UUID

import httpx

from .embeddings import embed_chunks, embed_text, embedding_model_name
from .models import SearchResult, TextChunk
from .vector_repository import VectorRepository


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
        model = embedding_model_name()
        embedded = await embed_chunks(ordered, self.ollama_client)
        return await self.repository.upsert(embedded, model)

    async def search(
        self, query: str, *, top_k: int | None = None, document_id: UUID | None = None
    ) -> list[SearchResult]:
        """Embed a query and return matching chunk payloads in similarity order."""
        if document_id is not None and not isinstance(document_id, UUID):
            raise ValueError("document_id must be a UUID.")
        if top_k is None:
            try:
                top_k = int(os.getenv("QDRANT_TOP_K", "5"))
            except ValueError as error:
                raise ValueError("QDRANT_TOP_K must be a positive integer.") from error
        if type(top_k) is not int or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        model = embedding_model_name()
        vector = await embed_text(query, self.ollama_client)
        return await self.repository.search(vector, model, top_k, document_id)

    async def delete_document(self, document_id: UUID) -> None:
        await self.repository.delete_document(document_id)
