Prerequisites:

- Python 3.12+
- PostgreSQL
- Ollama with `qwen3:4b`, optionally `deepseek-r1:8b` or another installed chat model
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
export QDRANT_URL="http://localhost:${QDRANT_PORT:-6333}"
python -m app.migrate
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Configuration:

- Database settings use `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB`
- `DATABASE_URL` optionally overrides them with a `postgresql://` URL
- Ollama defaults to `http://localhost:11434` and model `qwen3:4b`
- `GET /models` returns `{models: [{name, installed, loaded}], default_model}` using Ollama `/api/tags`, `/api/ps`, and `/api/show`
- Only models advertising `completion` are offered for chat, embedding-only models are rejected
- `POST /chat` accepts an optional `model` and rechecks installation and capabilities before streaming
- `OLLAMA_MODEL=qwen3:4b` sets the default when `model` is omitted, switching chat models does not change embeddings
- `OLLAMA_CHAT_TIMEOUT_SECONDS=300` controls the chat read timeout, allowing for initial model loading and slow generation
- Model discovery allows 10 seconds per upstream request and 25 seconds for the complete list
- Install additional chat models manually with `ollama pull deepseek-r1:8b`, then use Refresh models in the UI
- Model context includes up to `CHAT_HISTORY_MAX_EXCHANGES=20` recent complete exchanges and `CHAT_HISTORY_MAX_CHARS=24000` history characters
- Both limits must be positive integers and do not remove saved history or trim the current question and retrieved passages
- Database access uses an asyncpg connection pool and parameterized SQL in `app/repositories/`
- Add schema changes using the next numbered `migrations/NNNN_description.sql` file, then run `python -m app.migrate`
- Migrations run in version order, with checksums recorded in `schema_migrations`
- Each migration runs in a transaction, and a database lock prevents concurrent migration runs
- Existing conversations are kept when upgrading, and Docker runs migrations automatically
- The schema validation migration rejects incompatible existing columns, constraints, and indexes before the backend starts
- `POST /chat` accepts `conversation_id` and `message` and returns `text/event-stream`
- Optional `document_ids` scopes retrieval, omitted or `null` uses all ready documents, and `[]` disables retrieval
- `thinking` and `content` events carry `text`, while `done` carries the saved `assistant_message_id`
- `error` events carry a safe `message` and `status_code`, and validation errors before streaming use normal HTTP errors
- `sources` carries retrieved document references before generation, while the existing thinking, content, done, and error events keep their formats
- `done` is sent after the original prompt, final answer, and source metadata are committed together
- Use `app.services.chunking.chunk_text(text, document_id=..., metadata=...)` to split extracted document text
- Chunking defaults to 1000 characters with a target overlap of 200, configurable with `chunk_size` and `chunk_overlap`
- Each chunk contains `content`, a zero-based `chunk_index`, the optional `document_id`, and copied `metadata`

Vector storage and search:

- Verify Qdrant with `curl -f http://localhost:6333/readyz`
- Docker uses `QDRANT_URL=http://qdrant:6333`, while native Python uses `http://localhost:6333`
- Optional settings are `QDRANT_COLLECTION=document_embeddings`, `QDRANT_BATCH_SIZE=64`, and `QDRANT_TOP_K=5`
- Both batch size and Top-K must be positive integers
- Ingestion embeds and writes one Qdrant batch at a time to bound vector memory use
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
- Chat retrieves up to `QDRANT_TOP_K=5` chunks from completed documents, using the same embedding model for indexing and queries
- Missing selected documents return 404 and selected documents still processing return 409
- Search failures return a safe SSE error without saving an exchange, use No documents for ordinary chat if retrieval is unavailable
- Empty results tell the model to acknowledge missing document information
- Source metadata is saved in `message_sources` and returned with conversation history, including historical references to deleted files
- No standalone public vector search endpoint is exposed

Document uploads:

- Docker setup stays `docker-compose up --build -d` from the repository root
- Native setup uses the same dependency install and migration commands above
- Set `UPLOAD_DIR=./uploads` to choose the native upload directory and `MAX_UPLOAD_SIZE_MB=10` to change the per-file limit in MiB
- Compose stores originals in the persistent `uploads_data` volume at `/app/uploads`
- `POST /documents` accepts multipart field `file` with a PDF, TXT, `.md`, or `.markdown` file
- A request-body limit rejects oversized uploads before the multipart parser spools the entire file, allowing 64 KiB for its envelope in addition to the configured file limit
- Nginx forwards upload bodies without buffering them, and the backend still validates the exact file size
- `GET /documents` lists uploads, `GET /documents/{id}` reads status, and `DELETE /documents/{id}` deletes the original, vectors, and metadata
- Text files must use UTF-8 or BOM-marked UTF-16, and PDFs must contain extractable text without a password
- Extraction is limited to 1000 PDF pages and 2 million text characters
- One in-process task runs at a time, with PDF extraction and chunking isolated in a worker process
- Run one Uvicorn worker for this local workflow
- Tasks are not durable across restarts, interrupted uploads become failed at startup with vector cleanup attempted
- Failed documents keep their original file until deletion, and failed cleanup leaves a retryable record
- Delete and upload a failed document again to retry processing
- Ready document chunks are included in scoped chat prompts with numbered source references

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
TEST_QDRANT_URL=http://localhost:6333 python -m unittest discover -s tests -p test_retrieval.py -v
```

Code organization:

- `app/routers/` defines HTTP endpoints
- `app/services/` contains chat, document, model, and retrieval logic
- `app/repositories/` contains parameterized PostgreSQL queries and Qdrant operations
- `app/middleware/` contains upload request limits
- `app/config.py` owns chat history, request timeout, and upload settings
- `app/models.py` defines internal records and `app/schemas.py` defines API contracts
- `tests/` contains backend tests, including configuration checks that do not need a database
- See the [root README](../README.md) for full Docker setup and the architecture notes in [`docs/`](../docs/)
