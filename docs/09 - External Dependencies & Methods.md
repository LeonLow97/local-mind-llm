# External Dependencies & Methods

## Overview

- The project combines Python packages, JavaScript packages, local services, and container images.
- Backend dependency versions and ranges are in `backend/requirements.txt`.
- Frontend packages are in `frontend/package.json` and `frontend/package-lock.json`.
- Container images and service wiring are in `docker-compose.yml`, `backend/Dockerfile`, and `frontend/Dockerfile`.
- The application uses asynchronous network and database I/O. CPU or blocking work is kept in synchronous helpers and moved to a worker thread or process when needed.
- See [[01 - LLM System Architecture]] for how these pieces connect.

## Python runtime dependencies

| Dependency | Role in this repository | Main methods or APIs used |
|---|---|---|
| FastAPI | HTTP application, routers, dependency injection, upload handling, lifespan | `FastAPI`, `APIRouter`, `Depends`, `UploadFile`, async route handlers, lifespan |
| Starlette | ASGI response and request primitives used alongside FastAPI | `StreamingResponse`, `Request`, `Send` |
| Pydantic v2 | Request validation, response schemas, typed SSE event payloads | `BaseModel`, `Field`, `StringConstraints`, `model_validate`, `model_dump_json` |
| Uvicorn | ASGI server for FastAPI | Starts `app.main:app` in the backend container |
| httpx | Async communication with Ollama | Shared `AsyncClient`, `request`, `post`, `stream`, `raise_for_status`, `aiter_lines` |
| asyncpg | Async PostgreSQL driver with plain SQL | `create_pool`, `acquire`, `transaction`, `fetch`, `fetchrow`, `execute`, `executemany` |
| AnyIO | Async file access and cancellation-safe cleanup | `Path`, `open_file`, `CancelScope` |
| `langchain-text-splitters` | Recursive text chunking without the full LangChain framework | `RecursiveCharacterTextSplitter`, `split_text` |
| `qdrant-client` | Async vector collection and point operations | `AsyncQdrantClient`, `collection_exists`, `create_collection`, `upsert`, `query_points`, `delete` |
| `python-multipart` | Parses `multipart/form-data` uploads | Used by FastAPI for `UploadFile` fields |
| PyMuPDF | Extracts text from PDF pages | `pymupdf.open`, `page.get_text` |

## Frontend dependencies

| Dependency | Role | Main methods or APIs used |
|---|---|---|
| Vue 3 | Reactive interface and component system | `<script setup>`, Composition API, `ref`, `computed`, `watchEffect`, lifecycle hooks |
| `markdown-it` | Renders assistant Markdown | `MarkdownIt` parsing through `frontend/src/markdown.ts` |
| Vite and `@vitejs/plugin-vue` | Development server and production bundling | Vite dev/build commands and Vue single-file component plugin |
| TypeScript and `vue-tsc` | Static type checking for TypeScript and Vue components | `vue-tsc --noEmit` via `npm run typecheck` |
| Vitest and happy-dom | Frontend unit test runner and browser-like DOM | `vitest run` and happy-dom test environment |

`markdown-it` and Vue are frontend runtime dependencies. Vite, TypeScript, `vue-tsc`, Vitest, and happy-dom are development dependencies as declared in `frontend/package.json`.

## Local services and model runtimes

| Service | Role and project use |
|---|---|
| PostgreSQL 17 | Persistent conversations, messages, documents, and source references. Accessed through asyncpg and raw parameterized SQL. |
| Qdrant `v1.20.0` | Persistent vector collection and payload search. Accessed through `AsyncQdrantClient`. |
| Ollama | Local model server. Selected installed chat models use `/api/chat`. `embeddinggemma` uses `/api/embed`. `/api/tags`, `/api/ps`, and `/api/show` support discovery and capability checks. |
| Docker Compose | Runs PostgreSQL, Qdrant, FastAPI, and the frontend with persistent volumes. |
| Nginx | Serves the built Vue application and proxies `/api/` requests to FastAPI. `proxy_buffering off` supports SSE. |
| Python 3.12 | Backend container runtime. The image starts migrations before Uvicorn. |
| Node 22 | Frontend build runtime. The production container serves the build with Nginx. |

Ollama runs on the host in the default Compose configuration. The backend reaches it through `OLLAMA_BASE_URL`, which defaults to `http://host.docker.internal:11434` in Compose.

## Main implementation methods

### Async request and service orchestration

- FastAPI handlers and service methods use `async def` and `await` for requests that depend on external I/O.
- `asyncpg`, `httpx.AsyncClient`, and `AsyncQdrantClient` allow pending network operations to yield control to the event loop.
- This avoids tying up a worker thread while waiting for PostgreSQL, Ollama, or Qdrant.
- Sequential operations remain ordered where later work depends on an earlier result. For example, RAG must retrieve passages before it can build the final model prompt.

### Streaming with asynchronous generators

- `backend/app/services/ollama.py:stream_reply` asynchronously iterates Ollama NDJSON packets.
- `backend/app/services/chat.py:create_chat_stream` yields typed thinking, content, source, and completion events.
- `backend/app/streaming.py:stream_events` encodes those values as SSE while checking for disconnects.
- The frontend reads `fetch` response chunks and uses `AbortController` to stop the browser request.
- `frontend/src/composables/useCodeCopy.ts` uses the browser Clipboard API for individual code blocks. `frontend/src/markdown.ts` creates the copy controls and disables raw HTML and remote images.
- `frontend/src/components/ChatComposer.vue` uses composition events, `KeyboardEvent.isComposing`, and event timestamps to keep IME confirmation from sending a message. A 50 ms guard handles Safari event ordering without the deprecated `keyCode` property.

### Moving CPU or blocking work off the event loop

- `DocumentService._process_document` uses `ProcessPoolExecutor` and `run_in_executor` for `extract_chunks`. This moves PyMuPDF and chunking work into a worker process because PyMuPDF does not support multithreaded use.
- `embed_texts` uses `asyncio.to_thread` for decoding and validating large embedding responses.
- `VectorRepository.upsert` uses `asyncio.to_thread` for `_prepare_points`, which validates and builds point payloads before network writes.
- The extraction pool has one worker and ingestion uses a semaphore with capacity one. This bounds local processing rather than running multiple CPU-heavy jobs at once.

### Database and migration methods

- Repositories issue parameterized SQL directly with asyncpg. There is no ORM.
- `ConversationRepository.snapshot` and `save_exchange` use short transactions for consistency. The model request happens between them with no open database transaction.
- `backend/app/migrate.py:apply_migrations` applies versioned `.sql` files in order, checks SHA-256 checksums, and holds a PostgreSQL advisory lock while migrating.
- The project does not use SQLAlchemy or Alembic.

### Vector indexing and retrieval methods

- `VectorService.store_chunks` embeds and writes one bounded batch of ordered chunks at a time through `VectorRepository.upsert`.
- Qdrant writes use batched upserts with `wait=True`. Stable UUIDv5 point IDs make retrying the same document and chunk index idempotent.
- Query vectors are generated with the same embedding model used for indexed chunks. Qdrant `query_points` applies Top-K and document ID filters.
- `RetrievalService` checks the PostgreSQL document scope before and after Qdrant search so returned text stays within selected completed documents.

## Dependencies intentionally not used

- No full LangChain framework or Ollama Python SDK. The project uses the text-splitter package and Ollama HTTP endpoints directly.
- No SQLAlchemy or Alembic. SQL is written in repository modules and versioned migration files.
- No Redis, Celery, cloud file storage, WebSockets, or external hosted LLM API.
- Document background tasks are intentionally simple but not durable across server restarts.

## Further reading

- [[02 - LLM Inference (Ollama)]]
- [[03 - Conversation History & Context]]
- [[04 - Streaming (SSE)]]
- [[05 - Text Chunking]]
- [[06 - Embedding]]
- [[07 - Vector Database (Qdrant)]]
- [[08 - RAG]]
