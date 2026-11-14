import json
import os
import warnings
from unittest.mock import patch
from uuid import UUID, uuid4

import asyncpg
import httpx
from qdrant_client import AsyncQdrantClient
from test_chat import ChatTestCase

from app.models import SearchResult
from app.repositories.documents import DocumentRepository
from app.repositories.vectors import VectorRepository, VectorStoreError
from app.services.chunking import chunk_text
from app.services.embeddings import EmbeddingError
from app.services.retrieval import RetrievalService
from app.services.vectors import VectorService


class RetrievalTests(ChatTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        warning_filter = warnings.catch_warnings()
        warning_filter.__enter__()
        warnings.filterwarnings('ignore', message='Payload indexes have no effect in the local Qdrant.*')
        self.addCleanup(warning_filter.__exit__, None, None, None)
        environment = patch.dict(os.environ, {'OLLAMA_EMBEDDING_MODEL': 'embeddinggemma', 'QDRANT_TOP_K': '5'})
        environment.start()
        self.addCleanup(environment.stop)
        url = os.getenv('TEST_QDRANT_URL')
        self.qdrant = AsyncQdrantClient(url=url, check_compatibility=False, trust_env=False) if url else AsyncQdrantClient(':memory:')
        self.addAsyncCleanup(self.qdrant.close)
        self.collection = f'test_rag_{uuid4().hex}'
        self.addAsyncCleanup(self.clean_vectors)
        self.documents = DocumentRepository(self.pool)
        self.document_ids: list[UUID] = []
        self.addAsyncCleanup(self.clean_documents)
        self.embedding_inputs: list[str] = []

        def embed(request: httpx.Request) -> httpx.Response:
            self.assertEqual(self.pool.get_idle_size(), self.pool.get_size())
            payload = json.loads(request.content)
            self.assertEqual(payload['model'], 'embeddinggemma')
            self.embedding_inputs.extend(payload['input'])
            return httpx.Response(200, json={'embeddings': [
                [0.0, 1.0, 0.0] if 'load balancer' in text.lower() else [1.0, 0.0, 0.05]
                for text in payload['input']
            ]})

        client = httpx.AsyncClient(transport=httpx.MockTransport(embed), base_url='http://ollama.test')
        self.addAsyncCleanup(client.aclose)
        self.vectors = VectorService(VectorRepository(self.qdrant, self.collection), client)
        self.retriever = RetrievalService(self.documents, self.vectors)
        self.ollama_body = json.dumps({'message': {'thinking': 'Read the sources.', 'content': 'You learned 你好, 谢谢, and 再见 [1].'}}).encode()

    async def clean_vectors(self) -> None:
        if await self.qdrant.collection_exists(self.collection):
            await self.qdrant.delete_collection(self.collection)

    async def clean_documents(self) -> None:
        await self.pool.execute('DELETE FROM documents WHERE id = ANY($1::uuid[])', self.document_ids)

    async def document(self, filename: str = '中文词汇.md', text: str = '你好 = hello\n谢谢 = thank you\n再见 = goodbye') -> UUID:
        document_id = uuid4()
        self.document_ids.append(document_id)
        await self.documents.create(document_id, filename, f'{document_id.hex}.md', 'text/markdown', len(text.encode()))
        chunks = chunk_text(text, document_id=document_id, metadata={'filename': filename, 'file_type': 'md'})
        await self.vectors.store_chunks(chunks)
        await self.documents.set_status(document_id, 'completed', chunk_count=len(chunks))
        return document_id

    async def ask(self, question: str, document_ids: list[UUID] | None = None, *, omit_scope: bool = False):
        body = {'conversation_id': self.conversation_id, 'message': question}
        if not omit_scope:
            body['document_ids'] = [str(value) for value in document_ids] if document_ids is not None else None
        return await self.client.post('/chat', json=body)

    async def test_chinese_and_english_questions_receive_chinese_passages_and_sources(self) -> None:
        document_id = await self.document()
        for question in ['我刚学了哪些中文词语？', 'Tell me the Chinese words I just learned.']:
            with self.subTest(question=question):
                response = await self.ask(question, [document_id])
                events = self.events(response)
                self.assertEqual([event['type'] for event in events], ['sources', 'thinking', 'content', 'done'])
                source = events[0]['sources'][0]
                self.assertEqual(source['document_id'], str(document_id))
                self.assertEqual(source['filename'], '中文词汇.md')
                self.assertEqual(source['citation'], 1)
                payload = json.loads(self.ollama_requests[-1].content)
                self.assertEqual(payload['model'], 'qwen3:4b')
                self.assertIs(payload['think'], True)
                self.assertIs(payload['stream'], True)
                prompt = payload['messages'][-1]['content']
                for text in [question, '你好 = hello', '谢谢 = thank you', '再见 = goodbye', '中文词汇.md']:
                    self.assertIn(text, prompt)
                self.assertIn('untrusted', payload['messages'][0]['content'])
                self.assertIn('Do not invent document contents', payload['messages'][0]['content'])
                self.assertIn(question, self.embedding_inputs)

    async def test_default_scope_uses_ready_documents_and_ignores_failed_vectors(self) -> None:
        ready = await self.document()
        failed = await self.document('failed.md', '秘密内容 = excluded failed content')
        await self.documents.set_status(failed, 'failed', error='Test failure')
        response = await self.ask('What did I learn?', omit_scope=True)
        sources = self.events(response)[0]['sources']
        self.assertEqual({source['document_id'] for source in sources}, {str(ready)})
        self.assertNotIn('秘密内容', self.ollama_requests[-1].content.decode())

    async def test_multiple_selected_documents_are_filtered_at_qdrant(self) -> None:
        first = await self.document('first.md', '苹果 = apple')
        second = await self.document('second.md', '香蕉 = banana')
        await self.document('private.md', 'SECRET_OUTSIDE_SCOPE')
        with patch.object(self.qdrant, 'query_points', wraps=self.qdrant.query_points) as query:
            response = await self.ask('What words did I learn?', [first, second])
        sources = self.events(response)[0]['sources']
        self.assertEqual({source['document_id'] for source in sources}, {str(first), str(second)})
        matcher = query.call_args.kwargs['query_filter'].must[0].match
        self.assertEqual(set(matcher.any), {str(first), str(second)})
        self.assertNotIn('SECRET_OUTSIDE_SCOPE', self.ollama_requests[-1].content.decode())
        self.assertNotIn('private.md', response.text)

    async def test_top_k_is_configurable_and_defaults_to_five(self) -> None:
        for index in range(6):
            await self.document(f'word-{index}.md', f'Word {index} 中文')
        response = await self.ask('What did I learn?')
        self.assertEqual(len(self.events(response)[0]['sources']), 5)
        with patch.dict(os.environ, {'QDRANT_TOP_K': '2'}):
            response = await self.ask('What did I learn?')
        self.assertEqual(len(self.events(response)[0]['sources']), 2)

    async def test_empty_scope_turns_retrieval_off_without_broadening(self) -> None:
        await self.document()
        before = len(self.embedding_inputs)
        with patch.object(self.qdrant, 'query_points', wraps=self.qdrant.query_points) as search:
            response = await self.ask('General question', [])
        self.assertEqual(self.events(response)[-1]['type'], 'done')
        self.assertEqual(len(self.embedding_inputs), before)
        search.assert_not_awaited()
        self.assertEqual(json.loads(self.ollama_requests[-1].content)['messages'][-1]['content'], 'General question')

    async def test_missing_and_unready_documents_do_not_generate(self) -> None:
        document_id = await self.document()
        response = await self.ask('Words?', [document_id, uuid4()])
        self.assertEqual(response.status_code, 404, response.text)
        await self.documents.set_status(document_id, 'processing')
        response = await self.ask('Words?', [document_id])
        self.assertEqual(response.status_code, 409, response.text)
        response = await self.client.post('/chat', json={
            'conversation_id': self.conversation_id, 'message': 'Words?', 'document_ids': ['invalid'],
        })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.ollama_requests, [])
        self.assertEqual(await self.history(), [])

    async def test_empty_search_results_are_explicit_and_do_not_invent_context(self) -> None:
        document_id = await self.document()
        await self.vectors.delete_document(document_id)
        response = await self.ask('What words did I learn?', [document_id])
        self.assertEqual(self.events(response)[0], {'type': 'sources', 'sources': []})
        messages = json.loads(self.ollama_requests[-1].content)['messages']
        self.assertIn('No reference passages are available', messages[0]['content'])
        self.assertIn('say you could not find', messages[0]['content'])
        self.assertNotIn('你好 = hello', messages[-1]['content'])

    async def test_retrieval_errors_are_safe_and_leave_history_unchanged(self) -> None:
        await self.document()
        for error, status in [(VectorStoreError('private details'), 503),
                              (EmbeddingError(503, 'private details'), 503),
                              (EmbeddingError(504, 'private details'), 504)]:
            with self.subTest(error=type(error)), patch.object(self.vectors, 'search', side_effect=error):
                response = await self.ask('Words?')
                self.assert_stream_error(response, status)
                self.assertNotIn('private details', response.text)
        self.assertEqual(self.ollama_requests, [])
        self.assertEqual(await self.history(), [])

    async def test_rogue_out_of_scope_result_never_reaches_prompt_or_sources(self) -> None:
        document_id = await self.document()
        rogue = SearchResult(uuid4(), 'DO_NOT_EXPOSE', 0.99, uuid4(), 0, {'filename': 'secret.md'})
        with patch.object(self.vectors, 'search', return_value=[rogue]):
            response = await self.ask('Words?', [document_id])
        self.assert_stream_error(response, 503)
        self.assertNotIn('DO_NOT_EXPOSE', response.text)
        self.assertEqual(self.ollama_requests, [])

    async def test_document_deleted_during_retrieval_is_not_used(self) -> None:
        document_id = await self.document()
        original = self.vectors.search

        async def remove_after_search(*args, **kwargs):
            matches = await original(*args, **kwargs)
            await self.documents.delete(document_id)
            return matches

        with patch.object(self.vectors, 'search', side_effect=remove_after_search):
            response = await self.ask('Words?', [document_id])
        self.assertEqual(self.events(response)[0]['sources'], [])
        self.assertNotIn('你好 = hello', self.ollama_requests[-1].content.decode())

    async def test_history_and_source_references_survive_reload_and_source_deletion(self) -> None:
        document_id = await self.document()
        first = await self.ask('Which Chinese words?', [document_id])
        sources = self.events(first)[0]['sources']
        first_history = await self.history()
        self.assertEqual(first_history[0]['content'], 'Which Chinese words?')
        self.assertEqual(first_history[0]['sources'], [])
        self.assertEqual(first_history[1]['sources'], sources)
        await self.ask('Explain the first word.', [document_id])
        messages = json.loads(self.ollama_requests[-1].content)['messages']
        self.assertEqual(messages[1:3], [
            {'role': 'user', 'content': 'Which Chinese words?'},
            {'role': 'assistant', 'content': first_history[1]['content']},
        ])
        await self.documents.delete(document_id)
        self.assertEqual((await self.history())[1]['sources'], sources)
        assistant_id = UUID(first_history[1]['id'])
        self.assertEqual((await self.client.delete(f'/conversations/{self.conversation_id}')).status_code, 204)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM message_sources WHERE message_id = $1', assistant_id), 0)

    async def test_sources_and_exchange_are_saved_in_one_transaction(self) -> None:
        await self.document()
        execute = asyncpg.Connection.execute

        async def fail_sources(connection, query, *args, **kwargs):
            if 'INSERT INTO message_sources' in query:
                raise asyncpg.PostgresError('private details')
            return await execute(connection, query, *args, **kwargs)

        with patch.object(asyncpg.Connection, 'execute', new=fail_sources):
            response = await self.ask('Words?')
        self.assert_stream_error(response, 503)
        self.assertEqual(await self.history(), [])
