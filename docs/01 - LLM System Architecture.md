# LLM System Architecture

## Overview

- This project is a local document-aware chatbot built from a Vue 3 UI, FastAPI, Ollama, PostgreSQL, and Qdrant.
- Each service has a separate job:
  - **Vue** collects prompts, shows streaming answers, manages conversations, and uploads documents.
  - **FastAPI** validates requests and coordinates chat, retrieval, and document processing.
  - **Ollama** runs the selected installed chat model, such as `qwen3:4b` or `deepseek-r1:8b`, and `embeddinggemma` for vectors.
  - **PostgreSQL** stores conversations, messages, document metadata, and source references.
  - **Qdrant** stores and searches embedded document chunks.
  - **Local upload storage** keeps the original files.
- See [[02 - LLM Inference (Ollama)]], [[03 - Conversation History & Context]], [[04 - Streaming (SSE)]], and [[08 - RAG]].

## The architecture

The system separates user-facing coordination from model inference and persistence. Document text and vectors are prepared before a question needs them. At chat time, the backend retrieves only from the selected, completed documents and gives those passages to Ollama with the conversation context.

```mermaid
flowchart LR
    User[User] --> UI[Vue 3 UI]
    UI -->|HTTP JSON and SSE| Nginx[Nginx frontend proxy]
    Nginx -->|/api/chat, /api/models, /api/conversations, /api/documents| API[FastAPI]
    API --> Chat[Chat orchestration<br/>services/chat.py]
    API --> Doc[Document processing<br/>services/documents.py]
    Chat --> PG[(PostgreSQL<br/>conversation and document metadata)]
    Chat --> Embed[Embedding service<br/>Ollama /api/embed]
    Embed --> Ollama[Ollama runtime<br/>selected chat model and embeddinggemma]
    Chat --> QRepo[Vector service and repository]
    QRepo --> Q[(Qdrant<br/>chunk vectors and payloads)]
    Chat -->|/api/chat stream| Ollama
    Doc --> Files[(Persistent local uploads)]
    Doc --> PG
    Doc --> Chunk[Text extraction and chunking]
    Chunk --> Embed
    Embed --> QRepo
```

## Main interactions

### Document ingestion

1. The UI uploads a PDF, TXT, or Markdown file to `POST /documents`.
2. `DocumentService.upload` validates the file, saves it with a generated name, inserts a `pending` metadata row, and schedules an in-process task.
3. `extract_chunks` extracts text and calls `chunk_text`.
4. `VectorService.store_chunks` embeds the ordered chunks and upserts their vectors and payloads into Qdrant.
5. PostgreSQL changes the document status to `completed` only after the vector upsert succeeds.

### Chat and retrieval

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue UI
    participant API as FastAPI
    participant PG as PostgreSQL
    participant R as RetrievalService
    participant E as Ollama embeddinggemma
    participant Q as Qdrant
    participant L as Ollama selected chat model

    User->>UI: Ask a question and choose document scope
    UI->>API: POST /chat with conversation_id, message, document_ids, model
    API->>PG: snapshot conversation and ordered history
    PG-->>API: conversation version and messages
    Note over API,PG: The short transaction ends before model or vector requests
    API->>R: Validate selected documents
    R->>E: POST /api/embed for the question
    E-->>R: Query vector
    R->>Q: Search Top-K with document ID filter
    Q-->>R: Chunk text, scores, and payload metadata
    R-->>API: In-scope passages and source records
    API->>L: POST /api/chat with history and retrieved context
    loop Ollama response chunks
        L-->>API: thinking or content
        API-->>UI: SSE event
    end
    API->>PG: Atomically save user message, final answer, and sources
    PG-->>API: Commit
    API-->>UI: SSE done
```

The backend reads conversation history before inference so the model can use prior turns. The read transaction is released before waiting on Ollama or Qdrant. If generation succeeds, `save_exchange` writes both messages and source references in a short transaction. This avoids holding a PostgreSQL connection while generation may take time and prevents a failed generation from appearing as a completed exchange.

## Execution model

- Request handlers, database access, Ollama calls, Qdrant calls, and SSE delivery are asynchronous. They await network and file operations so one slow service does not block unrelated requests on the event loop.
- Document upload schedules an in-process `asyncio` task and returns the pending record before extraction and indexing finish.
- PDF extraction and chunking are synchronous functions run in a process pool. PyMuPDF is not safe for multithreaded use, and moving this work out of the event loop keeps request handling responsive.
- Small prompt construction and data mapping functions are synchronous because they transform already available in-memory values.
- See [[09 - External Dependencies & Methods]] for the concrete libraries and calls.

## Repository map

- `frontend/src/App.vue` composes the chat, conversation sidebar, document panel, and document scope selector.
- `frontend/src/api/chat.ts` sends `POST /chat` and parses the SSE events.
- `frontend/src/composables/` contains conversation state, document state, and code-copy behavior. `frontend/src/styles/` separates theme, layout, chat, Markdown, conversations, and document styles.
- `backend/app/main.py` creates shared PostgreSQL, Ollama, and Qdrant clients in the FastAPI lifespan. `AsyncExitStack` closes them in reverse order, including when startup fails.
- `backend/app/config.py` defines `ChatHistorySettings`, `UploadSettings`, and `chat_timeout_seconds` so environment parsing stays separate from business logic.
- `backend/app/dependencies.py` wires typed service and repository dependencies into routes.
- `backend/app/middleware/upload_limits.py` bounds upload bodies before multipart parsing.
- `backend/app/routers/chat.py`, `conversations.py`, `documents.py`, and `models.py` define the HTTP APIs.
- `backend/app/services/models.py` discovers model capabilities and validates chat selections. `frontend/src/composables/useModels.ts` manages the picker and saved selection.
- `backend/app/services/chat.py` coordinates a chat turn. Retrieval and prompt construction are in `services/retrieval.py` and `services/prompts.py`.
- `backend/app/services/documents.py` coordinates upload and ingestion.
- `backend/app/services/embeddings.py`, `services/vectors.py`, and `repositories/vectors.py` separate vector generation, service orchestration, and Qdrant operations.
- `backend/app/repositories/conversations.py` and `repositories/documents.py` use parameterized SQL through `asyncpg`.
- `backend/migrations/` contains ordered SQL migrations.
- `backend/tests/` contains backend tests. Frontend tests are kept beside the code they exercise.
- `docker-compose.yml` runs PostgreSQL, Qdrant, FastAPI, and the frontend. Ollama runs on the host and is reached through `OLLAMA_BASE_URL`.

## Why this design

- PostgreSQL is the source of truth for chat records and document status. Qdrant is specialized for nearest-vector search, while the original file remains in local storage.
- The backend reuses one asynchronous `httpx.AsyncClient` for Ollama chat and embeddings. Qdrant uses `AsyncQdrantClient`.
- Ingestion and retrieval are separate from HTTP route code. This keeps file, database, vector, and inference responsibilities understandable and testable.
- The local stack avoids a hosted model or vector service. The trade-off is that Ollama, PostgreSQL, Qdrant, and the application must all be available locally.

## Limits and failure behavior

- Document processing uses in-process background tasks. A server restart interrupts jobs. On startup, unfinished documents are marked failed and vector cleanup is attempted.
- Scanned PDFs need OCR, which is not implemented. Extraction, upload size, PDF page count, and text size have limits.
- Retrieval or model failures return safe errors through the chat stream. A failed generation does not save a fabricated assistant reply.
- Model prompts use at most 20 recent complete exchanges and 24000 history characters by default. PostgreSQL retains the full saved history. Character limits are not exact token counts, so unusually large questions or passages can still exceed a model's context window.
- See [[05 - Text Chunking]], [[06 - Embedding]], and [[07 - Vector Database (Qdrant)]] for the data preparation details.
