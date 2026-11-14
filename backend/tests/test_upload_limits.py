import unittest
from tempfile import SpooledTemporaryFile
from unittest.mock import patch

import httpx
from fastapi import FastAPI, UploadFile

from app.middleware.upload_limits import UploadBodyLimitMiddleware


class UploadLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.app = FastAPI()
        self.app.add_middleware(UploadBodyLimitMiddleware, max_file_bytes=64)
        self.accepted = 0

        @self.app.post('/documents')
        async def upload(file: UploadFile):
            self.accepted += 1
            return {'size': file.size}

        @self.app.post('/chat')
        async def chat():
            return {'ok': True}

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    async def test_declared_oversized_body_is_rejected_before_parsing(self) -> None:
        with patch('starlette.formparsers.SpooledTemporaryFile', wraps=SpooledTemporaryFile) as spool:
            response = await self.client.post('/documents', files={'file': ('large.txt', b'x' * 70000)})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.accepted, 0)
        spool.assert_not_called()

    async def test_chunked_body_is_bounded_and_partial_files_are_closed(self) -> None:
        files = []

        def spool(*args, **kwargs):
            file = SpooledTemporaryFile(*args, **kwargs)
            files.append(file)
            return file

        async def body():
            yield b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="test.txt"\r\n\r\n'
            yield b'x' * 1024
            yield b'x' * 70000
            yield b'\r\n--boundary--\r\n'

        with patch('starlette.formparsers.SpooledTemporaryFile', side_effect=spool):
            response = await self.client.post('/documents', content=body(), headers={
                'Content-Type': 'multipart/form-data; boundary=boundary',
            })
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(self.accepted, 0)
        self.assertTrue(files)
        self.assertTrue(all(file.closed for file in files))

    async def test_valid_uploads_and_unrelated_requests_are_preserved(self) -> None:
        response = await self.client.post('/documents', files={'file': ('small.txt', b'hello')})
        self.assertEqual(response.json(), {'size': 5})
        self.assertEqual((await self.client.post('/chat', content=b'x' * 70000)).status_code, 200)
