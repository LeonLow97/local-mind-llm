import asyncio
import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import anyio
from fastapi import UploadFile

from .document_extraction import ExtractionError, extract_chunks
from .document_repository import DocumentRepository
from .embeddings import EmbeddingError
from .models import Document
from .vector_service import VectorService

logger = logging.getLogger(__name__)
FILE_TYPES = {
    '.pdf': 'application/pdf', '.txt': 'text/plain',
    '.md': 'text/markdown', '.markdown': 'text/markdown',
}


class DocumentError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class UploadSettings:
    directory: Path
    max_size_bytes: int

    @classmethod
    def from_environment(cls) -> 'UploadSettings':
        directory = os.getenv('UPLOAD_DIR', 'uploads').strip()
        if not directory:
            raise ValueError('UPLOAD_DIR must not be empty.')
        try:
            megabytes = int(os.getenv('MAX_UPLOAD_SIZE_MB', '10'))
        except ValueError as error:
            raise ValueError('MAX_UPLOAD_SIZE_MB must be a positive integer.') from error
        if megabytes <= 0:
            raise ValueError('MAX_UPLOAD_SIZE_MB must be a positive integer.')
        return cls(Path(directory).expanduser().resolve(), megabytes * 1024 * 1024)


class DocumentService:
    """Single-worker, in-process ingestion. Jobs are intentionally not durable."""

    def __init__(
        self, repository: DocumentRepository, vectors: VectorService, settings: UploadSettings
    ) -> None:
        self.repository = repository
        self.vectors = vectors
        self.settings = settings
        self.tasks: dict[UUID, asyncio.Task[None]] = {}
        self.processing = asyncio.Semaphore(1)
        self.closing = False
        self.extraction_pool = ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context('spawn'),
        )

    async def initialize(self) -> None:
        await anyio.Path(self.settings.directory).mkdir(parents=True, exist_ok=True)
        for document in await self.repository.interrupt_unfinished():
            await self._fail(document.id, document.error or 'Processing interrupted.', cleanup=True)

    def _path(self, storage_name: str) -> Path:
        path = (self.settings.directory / storage_name).resolve()
        if path.parent != self.settings.directory or Path(storage_name).name != storage_name:
            raise DocumentError(503, 'Document storage is unavailable.')
        return path

    async def upload(self, file: UploadFile) -> Document:
        if self.closing:
            raise DocumentError(503, 'Document processing is shutting down. Please try again.')
        filename = (file.filename or '').replace('\\', '/').split('/')[-1].strip()
        suffix = Path(filename).suffix.lower()
        if suffix not in FILE_TYPES:
            raise DocumentError(415, 'Choose a PDF, TXT, or Markdown file.')
        if len(filename) > 255 or any(ord(character) < 32 for character in filename):
            raise DocumentError(422, 'Use a filename with at most 255 characters and no control characters.')
        declared_type = (file.content_type or '').split(';')[0].strip().lower()
        allowed_types = {FILE_TYPES[suffix], 'application/octet-stream', ''}
        if suffix in ('.md', '.markdown'):
            allowed_types.update({'text/plain', 'text/x-markdown'})
        if declared_type not in allowed_types:
            raise DocumentError(415, 'The file type does not match its extension.')
        if file.size is not None and file.size > self.settings.max_size_bytes:
            raise DocumentError(413, 'The file exceeds the upload size limit.')
        document_id = uuid4()
        storage_name = f'{document_id.hex}{suffix}'
        path = self._path(storage_name)
        saved = False
        created = False
        try:
            size = 0
            async with await anyio.open_file(path, 'xb') as output:
                created = True
                while data := await file.read(64 * 1024):
                    if size == 0 and suffix == '.pdf' and not data.startswith(b'%PDF-'):
                        raise DocumentError(415, 'The file is not a valid PDF.')
                    size += len(data)
                    if size > self.settings.max_size_bytes:
                        raise DocumentError(413, 'The file exceeds the upload size limit.')
                    await output.write(data)
            if size == 0:
                raise DocumentError(422, 'The file is empty.')
            document = await self.repository.create(
                document_id, filename, storage_name, FILE_TYPES[suffix], size,
            )
            task = asyncio.create_task(self._process(document_id), name=f'document-{document_id}')
            self.tasks[document_id] = task
            task.add_done_callback(lambda _: self.tasks.pop(document_id, None))
            saved = True
            return document
        except OSError as error:
            raise DocumentError(503, 'Could not save the document. Check the local upload directory.') from error
        finally:
            if created and not saved:
                try:
                    await anyio.Path(path).unlink(missing_ok=True)
                except OSError:
                    logger.exception('Could not remove an incomplete upload for %s', document_id)

    async def _process(self, document_id: UUID) -> None:
        cleanup = False
        try:
            async with self.processing:
                document = await self.repository.start(document_id)
                if document is None:
                    return
                chunks = await asyncio.get_running_loop().run_in_executor(
                    self.extraction_pool,
                    extract_chunks, self._path(document.storage_name),
                    Path(document.storage_name).suffix, document_id, document.filename,
                )
                # A failed or cancelled upsert may already have reached Qdrant.
                cleanup = True
                await self.vectors.store_chunks(chunks)
                await self.repository.set_status(document_id, 'completed', chunk_count=len(chunks))
        except asyncio.CancelledError:
            await self._fail(document_id, 'Processing stopped. Delete this document and upload it again.', cleanup=cleanup)
            raise
        except Exception as error:
            logger.exception('Document processing failed for %s', document_id)
            message = str(error) if isinstance(error, (ExtractionError, EmbeddingError)) else (
                'Could not process the document. Check the backend logs and try uploading again.'
            )
            await self._fail(document_id, message, cleanup=cleanup)

    async def _fail(self, document_id: UUID, message: str, *, cleanup: bool) -> None:
        if cleanup:
            try:
                await self.vectors.delete_document(document_id)
            except Exception:
                logger.exception('Document vector cleanup failed for %s', document_id)
                message += ' Vector cleanup is incomplete. Delete this document to retry cleanup.'
        try:
            await self.repository.set_status(document_id, 'failed', error=message)
        except Exception:
            logger.exception('Could not save failure status for document %s', document_id)

    async def delete(self, document_id: UUID) -> None:
        document = await self.repository.get(document_id)
        task = self.tasks.get(document_id)
        if task is not None:
            if not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        # Keep a retryable record until all external cleanup has succeeded.
        await self.repository.set_status(document_id, 'failed', error='Deletion incomplete. Delete again to retry.')
        try:
            await self.vectors.delete_document(document_id)
            await anyio.Path(self._path(document.storage_name)).unlink(missing_ok=True)
            await self.repository.delete(document_id)
        except Exception as error:
            logger.exception('Document deletion failed for %s', document_id)
            raise DocumentError(503, 'Could not delete the document. Please try again.') from error

    async def close(self) -> None:
        self.closing = True
        tasks = list(self.tasks.values())
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.to_thread(self.extraction_pool.shutdown, wait=True, cancel_futures=True)
