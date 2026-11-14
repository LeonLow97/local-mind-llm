from uuid import UUID

import asyncpg

from .models import Document, DocumentStatus


class DocumentNotFound(Exception):
    pass


class DocumentRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def create(
        self, document_id: UUID, filename: str, storage_name: str, content_type: str, size_bytes: int
    ) -> Document:
        row = await self.pool.fetchrow(
            """INSERT INTO documents (id, filename, storage_name, content_type, size_bytes)
               VALUES ($1, $2, $3, $4, $5) RETURNING *""",
            document_id, filename, storage_name, content_type, size_bytes,
        )
        return Document(**row)

    async def list_documents(self) -> list[Document]:
        rows = await self.pool.fetch("SELECT * FROM documents ORDER BY created_at DESC, id")
        return [Document(**row) for row in rows]

    async def get(self, document_id: UUID) -> Document:
        row = await self.pool.fetchrow("SELECT * FROM documents WHERE id = $1", document_id)
        if row is None:
            raise DocumentNotFound
        return Document(**row)

    async def start(self, document_id: UUID) -> Document | None:
        row = await self.pool.fetchrow(
            """UPDATE documents SET status = 'processing', updated_at = clock_timestamp()
               WHERE id = $1 AND status = 'pending' RETURNING *""", document_id,
        )
        return Document(**row) if row else None

    async def set_status(
        self, document_id: UUID, status: DocumentStatus, *, error: str | None = None, chunk_count: int = 0
    ) -> None:
        await self.pool.execute(
            """UPDATE documents SET status = $2, error = $3, chunk_count = $4,
               updated_at = clock_timestamp() WHERE id = $1""",
            document_id, status, error, chunk_count,
        )

    async def interrupt_unfinished(self) -> list[Document]:
        rows = await self.pool.fetch(
            """UPDATE documents SET status = 'failed',
               error = 'Processing interrupted. Delete this document and upload it again.',
               updated_at = clock_timestamp()
               WHERE status IN ('pending', 'processing') RETURNING *"""
        )
        return [Document(**row) for row in rows]

    async def delete(self, document_id: UUID) -> None:
        await self.pool.execute("DELETE FROM documents WHERE id = $1", document_id)
