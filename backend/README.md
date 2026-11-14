Prerequisites:

- Python 3.10+
- PostgreSQL
- Ollama with `qwen3:4b`
- Qdrant, started with Compose below

Embedding model setup:

- Keep Ollama running and download the embedding model:

```sh
ollama pull embeddinggemma
```

- Embeddings reuse the existing `OLLAMA_BASE_URL`
- Optional overrides in the root `.env` are `OLLAMA_EMBEDDING_MODEL=embeddinggemma` and `EMBEDDING_BATCH_SIZE=32`
- Batch size must be a positive integer

Start PostgreSQL and Qdrant from the repository root:

```sh
docker-compose up -d postgres qdrant
```

Install dependencies, apply SQL migrations, and start the server:

```sh
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
set -a
source ../.env
set +a
export OLLAMA_BASE_URL=http://localhost:11434
export QDRANT_URL=http://localhost:6333
python -m app.migrate
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Configuration:

- Database settings use `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB`
- `DATABASE_URL` optionally overrides them with a `postgresql://` URL
- Ollama defaults to `http://localhost:11434` and model `qwen3:4b`
- Database access uses an asyncpg connection pool and parameterized SQL in `app/repositories.py`
- Add schema changes using the next numbered `migrations/NNNN_description.sql` file, then run `python -m app.migrate`
- Migrations run in version order, with checksums recorded in `schema_migrations`
- Each migration runs in a transaction, and a database lock prevents concurrent migration runs
- Existing conversations are kept when upgrading, and Docker runs migrations automatically
- The schema validation migration rejects incompatible existing columns, constraints, and indexes before the backend starts
- `POST /chat` accepts `conversation_id` and `message` and returns `text/event-stream`
- `thinking` and `content` events carry `text`, while `done` carries the saved `assistant_message_id`
- `error` events carry a safe `message` and `status_code`, and validation errors before streaming use normal HTTP errors
- `done` is sent after the exchange is committed, with only the final answer saved
- Use `app.chunking.chunk_text(text, document_id=..., metadata=...)` to split extracted document text
- Chunking defaults to 1000 characters with a target overlap of 200, configurable with `chunk_size` and `chunk_overlap`
- Each chunk contains `content`, a zero-based `chunk_index`, the optional `document_id`, and copied `metadata`

Vector storage and search:

- Verify Qdrant with `curl -f http://localhost:6333/readyz`
- Docker uses `QDRANT_URL=http://qdrant:6333`, while native Python uses `http://localhost:6333`
- Optional settings are `QDRANT_COLLECTION=document_embeddings`, `QDRANT_BATCH_SIZE=64`, and `QDRANT_TOP_K=5`
- Both batch size and Top-K must be positive integers
- `app.dependencies.get_vector_service` provides the lifespan-managed Qdrant and Ollama clients
- `await service.store_chunks(chunks)` embeds chunk records and stores their text and metadata, with a document UUID required
- `await service.search(query, top_k=5, document_id=None)` returns ranked chunks with similarity scores
- `await service.delete_document(document_id)` removes only that document's points
- Collection creation is lazy and uses the actual embedding dimension with cosine similarity
- Existing collection dimensions, distance, and embedding model must match, including recorded model metadata
- Choose a new collection name when changing models, existing collections are never silently replaced
- Retrying the same document UUID and chunk indices reuses point UUIDs, and `VectorWriteError.completed_ids` reports confirmed earlier batches
- A failed batch may have reached Qdrant, so retry all of the same chunks after a write error
- Replacing a document with fewer chunks requires deleting its old points first
- No vector routes or chat retrieval are enabled

Document uploads:

- Docker setup stays `docker-compose up --build -d` from the repository root
- Native setup uses the same dependency install and migration commands above
- Set `UPLOAD_DIR=./uploads` to choose the native upload directory and `MAX_UPLOAD_SIZE_MB=10` to change the per-file limit in MiB
- Compose stores originals in the persistent `uploads_data` volume at `/app/uploads`
- `POST /documents` accepts multipart field `file` with a PDF, TXT, `.md`, or `.markdown` file
- `GET /documents` lists uploads, `GET /documents/{id}` reads status, and `DELETE /documents/{id}` deletes the original, vectors, and metadata
- Text files must use UTF-8 or BOM-marked UTF-16, and PDFs must contain extractable text without a password
- Extraction is limited to 1000 PDF pages and 2 million text characters
- One in-process task runs at a time, with PDF extraction and chunking isolated in a worker process
- Run one Uvicorn worker for this local workflow
- Tasks are not durable across restarts, interrupted uploads become failed at startup with vector cleanup attempted
- Failed documents keep their original file until deletion, and failed cleanup leaves a retryable record
- Delete and upload a failed document again to retry processing
- Document content is indexed without changing chat prompts

- Tests use a separate PostgreSQL database and mock Ollama
- Create the test database once from the repository root:

```sh
docker-compose exec postgres createdb -U llm llm_chat_test
```

Then, from `backend/` with the virtual environment active, install test dependencies and run migrations and tests:

```sh
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://llm:llm_local@localhost:5432/llm_chat_test
DATABASE_URL="$TEST_DATABASE_URL" python -m app.migrate
python -m unittest discover -s tests -v
```

- Use your configured credentials and port if they differ
- Vector tests normally use in-memory Qdrant and mocked embeddings
- To run the same tests against the local Qdrant server with disposable test collections:

```sh
TEST_QDRANT_URL=http://localhost:6333 python -m unittest discover -s tests -p test_vectors.py -v
TEST_QDRANT_URL=http://localhost:6333 python -m unittest discover -s tests -p test_documents.py -v
```

- See the [root README](../README.md) for full Docker setup
