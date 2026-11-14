import logging
from dataclasses import dataclass
from uuid import UUID

from app.models import Document, SearchResult, Source
from app.repositories.documents import DocumentNotFound, DocumentRepository
from app.repositories.vectors import VectorStoreError
from app.services.embeddings import EmbeddingError
from app.services.vectors import VectorService


logger = logging.getLogger(__name__)


class RetrievalError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class RetrievedContext:
    chunks: list[SearchResult]
    sources: list[Source]


class RetrievalService:
    def __init__(self, documents: DocumentRepository, vectors: VectorService) -> None:
        self.documents = documents
        self.vectors = vectors

    async def scope(self, document_ids: list[UUID] | None) -> dict[UUID, Document]:
        documents = await self.documents.retrieval_scope(document_ids)
        scope = {document.id: document for document in documents}
        if document_ids is not None and set(document_ids) != scope.keys():
            raise DocumentNotFound
        if any(document.status != 'completed' for document in documents):
            raise RetrievalError(409, 'Selected documents are not ready. Wait for processing or change the document scope.')
        return scope

    async def retrieve(self, question: str, scope: dict[UUID, Document]) -> RetrievedContext:
        if not scope:
            return RetrievedContext([], [])
        try:
            chunks = await self.vectors.search(question, document_ids=list(scope))
        except (EmbeddingError, VectorStoreError, ValueError) as error:
            logger.warning('Document retrieval failed', exc_info=True)
            status = 504 if isinstance(error, EmbeddingError) and error.status_code == 504 else 503
            raise RetrievalError(status, 'Document search is unavailable. Please retry or choose No documents.') from error
        # Recheck after the external requests so deleted/failed documents are not used.
        current = {document.id: document for document in await self.documents.retrieval_scope(list(scope))
                   if document.status == 'completed'}
        if any(chunk.document_id not in scope for chunk in chunks):
            raise RetrievalError(503, 'Document search returned an invalid scope. Please try again.')
        chunks = [chunk for chunk in chunks if chunk.document_id in current]
        sources = [Source(
            citation=index + 1, chunk_id=chunk.chunk_id, document_id=chunk.document_id,
            filename=current[chunk.document_id].filename, chunk_index=chunk.chunk_index,
            score=chunk.score, metadata=chunk.metadata,
        ) for index, chunk in enumerate(chunks)]
        return RetrievedContext(chunks, sources)
