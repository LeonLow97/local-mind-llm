import asyncio
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import warnings
from unittest.mock import patch
from uuid import UUID, uuid4

import asyncpg
import httpx
import pymupdf
from fastapi import UploadFile
from qdrant_client import AsyncQdrantClient

from app.chunking import chunk_text
from app.dependencies import get_document_service
from app.document_extraction import ExtractionError, extract_text
from app.document_repository import DocumentRepository
from app.document_service import DocumentError, DocumentService, UploadSettings
from app.main import app
from app.migrate import apply_migrations
from app.vector_repository import VectorRepository, VectorStoreError
from app.vector_service import VectorService


def pdf_bytes(text: str = 'A load balancer distributes network traffic.', *, encrypted: bool = False) -> bytes:
    with pymupdf.open() as document:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
        return document.tobytes(**({
            'encryption': pymupdf.PDF_ENCRYPT_AES_256, 'owner_pw': 'owner', 'user_pw': 'secret',
        } if encrypted else {}))


class ExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name, 'document')

    def test_pdf_text_extraction(self) -> None:
        self.path.write_bytes(pdf_bytes())
        self.assertIn('A load balancer distributes network traffic.', extract_text(self.path, '.pdf'))

    def test_text_encodings_and_markdown_are_preserved(self) -> None:
        text = '# Architecture\n\n你好, world'
        for encoding in ['utf-8', 'utf-8-sig', 'utf-16']:
            with self.subTest(encoding=encoding):
                self.path.write_bytes(text.encode(encoding))
                self.assertEqual(extract_text(self.path, '.md'), text)

    def test_invalid_binary_and_blank_text_are_rejected(self) -> None:
        for data in [b'\xff\xfe\x80', b'hello\x00world', b'  \n', b'']:
            with self.subTest(data=data), self.assertRaises(ExtractionError):
                self.path.write_bytes(data)
                extract_text(self.path, '.txt')

    def test_unreadable_scanned_and_encrypted_pdfs_are_rejected(self) -> None:
        for data in [b'%PDF-broken', pdf_bytes(''), pdf_bytes(encrypted=True)]:
            with self.subTest(length=len(data)), self.assertRaises(ExtractionError):
                self.path.write_bytes(data)
                extract_text(self.path, '.pdf')


class DocumentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        environment = patch.dict(os.environ, {'OLLAMA_EMBEDDING_MODEL': 'embeddinggemma', 'EMBEDDING_BATCH_SIZE': '2'})
        environment.start()
        self.addCleanup(environment.stop)
        warning_filter = warnings.catch_warnings()
        warning_filter.__enter__()
        warnings.filterwarnings('ignore', message='Payload indexes have no effect in the local Qdrant.*')
        self.addCleanup(warning_filter.__exit__, None, None, None)
        database_url = os.getenv('TEST_DATABASE_URL', 'postgresql://llm:llm_local@localhost:5432/llm_chat_test')
        admin = await asyncpg.connect(database_url)
        self.addAsyncCleanup(admin.close)
        schema = f'test_documents_{uuid4().hex}'
        await admin.execute(f'CREATE SCHEMA "{schema}"')
        self.addAsyncCleanup(admin.execute, f'DROP SCHEMA "{schema}" CASCADE')
        self.pool = await asyncpg.create_pool(database_url, min_size=1, max_size=3, server_settings={'search_path': schema})
        self.addAsyncCleanup(self.pool.close)
        async with self.pool.acquire() as connection:
            await apply_migrations(connection)
        self.repository = DocumentRepository(self.pool)
        url = os.getenv('TEST_QDRANT_URL')
        self.qdrant = (
            AsyncQdrantClient(url=url, check_compatibility=False, trust_env=False)
            if url else AsyncQdrantClient(':memory:')
        )
        self.addAsyncCleanup(self.qdrant.close)
        self.collection = f'test_documents_{uuid4().hex}'
        self.addAsyncCleanup(self.clean_vectors)
        self.vector_repository = VectorRepository(self.qdrant, self.collection, batch_size=2)
        self.requests: list[dict] = []
        self.started, self.released, self.cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.block_embeddings = False
        self.embedding_status = 200

        async def embed(request: httpx.Request) -> httpx.Response:
            self.assertEqual(self.pool.get_idle_size(), self.pool.get_size())
            self.requests.append(json.loads(request.content))
            self.started.set()
            if self.block_embeddings:
                try:
                    await self.released.wait()
                except asyncio.CancelledError:
                    self.cancelled.set()
                    raise
            return httpx.Response(self.embedding_status, json={
                'embeddings': [[1.0, (len(text) % 7) / 10, 0.1] for text in self.requests[-1]['input']],
            })

        ollama = httpx.AsyncClient(transport=httpx.MockTransport(embed), base_url='http://ollama.test')
        self.addAsyncCleanup(ollama.aclose)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = UploadSettings(Path(self.temporary.name).resolve(), 1024 * 1024)
        self.service = DocumentService(self.repository, VectorService(self.vector_repository, ollama), self.settings)
        self.addAsyncCleanup(self.service.close)
        await self.service.initialize()
        app.dependency_overrides[get_document_service] = lambda: self.service
        self.addCleanup(app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    async def clean_vectors(self) -> None:
        if await self.qdrant.collection_exists(self.collection):
            await self.qdrant.delete_collection(self.collection)

    async def upload(self, name: str = 'notes.txt', data: bytes = b'Load balancers distribute traffic.', mime: str = 'text/plain') -> dict:
        response = await self.client.post('/documents', files={'file': (name, data, mime)})
        self.assertEqual(response.status_code, 202, response.text)
        document = response.json()
        self.assertNotIn('storage_name', document)
        return document

    async def finish(self, document: dict) -> dict:
        task = self.service.tasks.get(UUID(document['id']))
        if task:
            await asyncio.wait_for(asyncio.shield(task), 15)
        response = await self.client.get(f"/documents/{document['id']}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_upload_extract_chunk_embed_index_and_list(self) -> None:
        text = '\n\n'.join(f'Paragraph {index}: ' + 'architecture ' * 50 for index in range(6))
        accepted = await self.upload('architecture.md', text.encode(), 'text/markdown')
        self.assertEqual(accepted['status'], 'pending')
        document = await self.finish(accepted)
        self.assertEqual(document['status'], 'completed', document)
        expected = chunk_text(text)
        self.assertEqual(document['chunk_count'], len(expected))
        self.assertEqual([text for request in self.requests for text in request['input']], [chunk.content for chunk in expected])
        self.assertTrue(all(request['model'] == 'embeddinggemma' for request in self.requests))
        stored = await self.repository.get(UUID(document['id']))
        self.assertEqual((self.settings.directory / stored.storage_name).read_text(), text)
        matches = await self.vector_repository.search([1.0, 0.0, 0.0], 'embeddinggemma', 100, stored.id)
        ordered = sorted(matches, key=lambda match: match.chunk_index)
        self.assertEqual([match.content for match in ordered], [chunk.content for chunk in expected])
        self.assertTrue(all(match.document_id == stored.id and match.metadata['filename'] == 'architecture.md' for match in matches))
        self.assertEqual([item['id'] for item in (await self.client.get('/documents')).json()], [document['id']])

    async def test_pdf_and_txt_uploads_are_processed(self) -> None:
        for name, data, mime in [('notes.pdf', pdf_bytes(), 'application/pdf'), ('notes.txt', b'Hello world', 'text/plain')]:
            with self.subTest(name=name):
                document = await self.finish(await self.upload(name, data, mime))
                self.assertEqual(document['status'], 'completed', document)
                self.assertGreater(document['chunk_count'], 0)

    async def test_upload_returns_before_processing_completes_and_status_is_visible(self) -> None:
        self.block_embeddings = True
        document = await self.upload()
        await asyncio.wait_for(self.started.wait(), 15)
        self.assertEqual((await self.client.get(f"/documents/{document['id']}")).json()['status'], 'processing')
        self.released.set()
        self.assertEqual((await self.finish(document))['status'], 'completed')

    async def test_invalid_types_sizes_and_empty_files_are_rejected_without_orphans(self) -> None:
        cases = [
            ('file.exe', b'bad', 'application/octet-stream', 415),
            ('file.txt', b'text', 'image/png', 415),
            ('file.pdf', b'not a pdf', 'application/pdf', 415),
            ('empty.txt', b'', 'text/plain', 422),
            ('large.txt', b'x' * (self.settings.max_size_bytes + 1), 'text/plain', 413),
        ]
        for name, data, mime, status in cases:
            with self.subTest(name=name):
                response = await self.client.post('/documents', files={'file': (name, data, mime)})
                self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(await self.repository.list_documents(), [])
        self.assertEqual(list(self.settings.directory.iterdir()), [])
        self.assertEqual(self.requests, [])

    async def test_size_limit_is_enforced_while_copying_even_without_reported_size(self) -> None:
        file = UploadFile(filename='large.txt', file=io.BytesIO(b'x' * (self.settings.max_size_bytes + 1)))
        try:
            with self.assertRaises(DocumentError) as failure:
                await self.service.upload(file)
            self.assertEqual(failure.exception.status_code, 413)
            self.assertEqual(list(self.settings.directory.iterdir()), [])
        finally:
            await file.close()

    async def test_original_names_cannot_choose_storage_paths_and_duplicates_are_unique(self) -> None:
        first = await self.finish(await self.upload('../../notes.TXT'))
        second = await self.finish(await self.upload('../../notes.TXT'))
        self.assertEqual(first['filename'], 'notes.TXT')
        self.assertNotEqual(first['id'], second['id'])
        for document in [first, second]:
            stored = await self.repository.get(UUID(document['id']))
            self.assertEqual(stored.storage_name, f'{stored.id.hex}.txt')
            self.assertTrue((self.settings.directory / stored.storage_name).is_file())
        listing = (await self.client.get('/documents')).json()
        self.assertEqual([document['id'] for document in listing], [second['id'], first['id']])

    async def test_extraction_failure_is_recorded_without_embeddings(self) -> None:
        for data in [b'  \n', b'\x00binary', b'\xffbad']:
            with self.subTest(data=data):
                document = await self.finish(await self.upload(data=data))
                self.assertEqual(document['status'], 'failed')
                self.assertTrue(document['error'])
                self.assertEqual(document['chunk_count'], 0)
        self.assertEqual(self.requests, [])

    async def test_embedding_failure_leaves_no_vectors_and_retains_tracked_original(self) -> None:
        self.embedding_status = 503
        document = await self.finish(await self.upload())
        self.assertEqual(document['status'], 'failed')
        self.assertEqual(document['chunk_count'], 0)
        self.assertFalse(await self.qdrant.collection_exists(self.collection))
        stored = await self.repository.get(UUID(document['id']))
        self.assertTrue((self.settings.directory / stored.storage_name).is_file())

    async def test_partial_index_failure_is_cleaned_up_and_never_completed(self) -> None:
        original = self.qdrant.upsert

        async def failed_write(*args, **kwargs):
            await original(*args, **kwargs)
            raise httpx.ReadTimeout('private internal details')

        with patch.object(self.qdrant, 'upsert', side_effect=failed_write):
            document = await self.finish(await self.upload(data=b'Architecture details. ' * 150))
        self.assertEqual(document['status'], 'failed')
        self.assertNotIn('private', document['error'])
        self.assertEqual((await self.qdrant.count(self.collection, exact=True)).count, 0)

    async def test_delete_removes_only_its_file_metadata_and_vectors(self) -> None:
        first = await self.finish(await self.upload())
        second = await self.finish(await self.upload('other.txt', b'Other document'))
        stored = await self.repository.get(UUID(first['id']))
        other = await self.repository.get(UUID(second['id']))
        response = await self.client.delete(f"/documents/{first['id']}")
        self.assertEqual(response.status_code, 204, response.text)
        self.assertFalse((self.settings.directory / stored.storage_name).exists())
        self.assertTrue((self.settings.directory / other.storage_name).exists())
        self.assertEqual((await self.client.get(f"/documents/{first['id']}")).status_code, 404)
        matches = await self.vector_repository.search([1.0, 0.0, 0.0], 'embeddinggemma', 10)
        self.assertTrue(matches)
        self.assertEqual({match.document_id for match in matches}, {other.id})

    async def test_delete_cancels_active_inference_before_removing_resources(self) -> None:
        self.block_embeddings = True
        document = await self.upload()
        await asyncio.wait_for(self.started.wait(), 15)
        response = await self.client.delete(f"/documents/{document['id']}")
        self.assertEqual(response.status_code, 204, response.text)
        self.assertTrue(self.cancelled.is_set())
        self.assertNotIn(UUID(document['id']), self.service.tasks)
        self.assertEqual(list(self.settings.directory.iterdir()), [])
        self.assertEqual(await self.repository.list_documents(), [])

    async def test_delete_pending_document_prevents_later_processing(self) -> None:
        self.block_embeddings = True
        first = await self.upload()
        await asyncio.wait_for(self.started.wait(), 15)
        second = await self.upload('queued.txt', b'Queued document')
        self.assertEqual((await self.client.get(f"/documents/{second['id']}")).json()['status'], 'pending')
        self.assertEqual((await self.client.delete(f"/documents/{second['id']}")).status_code, 204)
        self.released.set()
        await self.finish(first)
        self.assertEqual(len(self.requests), 1)

    async def test_cleanup_failure_keeps_retryable_record_and_file(self) -> None:
        document = await self.finish(await self.upload())
        stored = await self.repository.get(UUID(document['id']))
        with patch.object(self.service.vectors, 'delete_document', side_effect=VectorStoreError('private details')):
            response = await self.client.delete(f"/documents/{document['id']}")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private', response.text)
        self.assertEqual((await self.repository.get(stored.id)).status, 'failed')
        self.assertTrue((self.settings.directory / stored.storage_name).exists())
        self.assertEqual((await self.client.delete(f"/documents/{document['id']}")).status_code, 204)

    async def test_processing_cleanup_failure_is_visible_and_can_be_deleted_later(self) -> None:
        with patch.object(self.service.vectors, 'store_chunks', side_effect=VectorStoreError('private details')), patch.object(
            self.service.vectors, 'delete_document', side_effect=VectorStoreError('private details'),
        ):
            document = await self.finish(await self.upload())
        self.assertEqual(document['status'], 'failed')
        self.assertIn('cleanup is incomplete', document['error'])
        self.assertNotIn('private', document['error'])
        self.assertEqual((await self.client.delete(f"/documents/{document['id']}")).status_code, 204)

    async def test_database_insert_failure_removes_the_original_file(self) -> None:
        with patch.object(self.repository, 'create', side_effect=OSError('private details')):
            response = await self.client.post('/documents', files={'file': ('notes.txt', b'Hello', 'text/plain')})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private', response.text)
        self.assertEqual(list(self.settings.directory.iterdir()), [])

    async def test_storage_failure_does_not_remove_an_existing_file(self) -> None:
        document_id = uuid4()
        path = self.settings.directory / f'{document_id.hex}.txt'
        path.write_bytes(b'Existing original')
        with patch('app.document_service.uuid4', return_value=document_id):
            response = await self.client.post('/documents', files={'file': ('notes.txt', b'New upload', 'text/plain')})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(path.read_bytes(), b'Existing original')
        self.assertEqual(await self.repository.list_documents(), [])

    async def test_restart_marks_unfinished_documents_failed_and_cleans_vectors(self) -> None:
        document = await self.finish(await self.upload())
        stored = await self.repository.get(UUID(document['id']))
        await self.repository.set_status(stored.id, 'processing')
        await self.service.initialize()
        refreshed = await self.repository.get(stored.id)
        self.assertEqual(refreshed.status, 'failed')
        self.assertIn('interrupted', refreshed.error)
        self.assertEqual((await self.qdrant.count(self.collection, exact=True)).count, 0)

    async def test_shutdown_cancels_jobs_and_marks_them_failed(self) -> None:
        self.block_embeddings = True
        document = await self.upload()
        await asyncio.wait_for(self.started.wait(), 15)
        await self.service.close()
        self.assertTrue(self.cancelled.is_set())
        self.assertEqual((await self.repository.get(UUID(document['id']))).status, 'failed')
        response = await self.client.post('/documents', files={'file': ('notes.txt', b'Hello', 'text/plain')})
        self.assertEqual(response.status_code, 503)

    async def test_invalid_and_missing_ids_and_missing_upload(self) -> None:
        for method in [self.client.get, self.client.delete]:
            self.assertEqual((await method('/documents/not-a-uuid')).status_code, 422)
            self.assertEqual((await method(f'/documents/{uuid4()}')).status_code, 404)
        self.assertEqual((await self.client.post('/documents')).status_code, 422)

    async def test_upload_settings_validate_configuration(self) -> None:
        for value in ['', '0', '-1', 'bad']:
            with self.subTest(value=value), patch.dict(os.environ, {'MAX_UPLOAD_SIZE_MB': value}):
                with self.assertRaises(ValueError):
                    UploadSettings.from_environment()
        with patch.dict(os.environ, {'UPLOAD_DIR': ' '}), self.assertRaises(ValueError):
            UploadSettings.from_environment()
