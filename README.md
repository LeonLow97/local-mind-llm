# Local LLM Chat

## Overview

A local chatbot built with Vue 3, TypeScript, FastAPI, PostgreSQL, and Ollama (`qwen3:4b`).

- Stream thinking and Markdown answers, with a Stop button and collapsible thinking
- Create, reopen, rename, and delete saved conversations
- Start in dark mode, with a light mode toggle
- Split extracted document text through a reusable backend chunking service
- Embed document chunks with Ollama and store, search, or delete them through backend Qdrant services
- Upload PDF, TXT, and Markdown files from Documents, track processing, and delete them

## Setup

### 1. Start Ollama

- Install Ollama and Docker with Compose v2, then start Docker
- Run this if the Ollama app or service is not already running:

```sh
ollama serve
```

- Keep Ollama running and download the model in a second terminal:

```sh
ollama pull qwen3:4b
ollama pull embeddinggemma
```

- Optionally check the model in the terminal, then type `/bye` to exit the CLI chat:

```sh
ollama run qwen3:4b
```

### 2. Configure the project

- Edit the root `.env`, or create it from [`.env.example`](.env.example) if it is missing
- Choose available host ports and set your database credentials:

```dotenv
FRONTEND_PORT=3000
BACKEND_PORT=8000
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=llm
POSTGRES_PASSWORD=llm_local
POSTGRES_DB=llm_chat
OLLAMA_BASE_URL=http://host.docker.internal:11434
OLLAMA_MODEL=qwen3:4b
OLLAMA_EMBEDDING_MODEL=embeddinggemma
QDRANT_URL=http://qdrant:6333
QDRANT_PORT=6333
QDRANT_COLLECTION=document_embeddings
QDRANT_BATCH_SIZE=64
QDRANT_TOP_K=5
MAX_UPLOAD_SIZE_MB=10
```

- Compose supplies the backend's internal database host and port automatically
- `host.docker.internal` connects the Docker backend to Ollama on your host
- Native backend development uses `OLLAMA_BASE_URL=http://localhost:11434`
- Native backend development uses `QDRANT_URL=http://localhost:6333`
- `QDRANT_PORT` changes the host port only, while Compose services use port 6333 internally

### 3. Start the application

- Run this single command from the repository root:

```sh
docker-compose up --build -d
```

- This starts PostgreSQL and Qdrant, applies pending SQL migrations, then starts FastAPI and the frontend
- Migrations run automatically when the backend starts
- Ollama should already be running on your host from step 1
- Docker Compose plugin users can use `docker compose up --build -d`

### 4. Open the application

- [Chat UI](http://localhost:3000)
- [API docs](http://localhost:8000/docs)
- Use your configured ports if they differ
- Open **Documents** in the top bar to upload files and watch processing status
- The default upload limit is 10 MiB per file, configurable with `MAX_UPLOAD_SIZE_MB`
- Wait for **Ready** to confirm indexing completed, documents do not affect chat answers yet
- Verify Qdrant is ready and inspect its collections:

```sh
curl -f http://localhost:6333/readyz
curl -f http://localhost:6333/collections
```

- The document collection is created on the first storage or search operation, so an empty collection list is expected initially

### Optional maintenance

- Check services: `docker-compose ps`
- Follow logs: `docker-compose logs -f`
- Stop services: `docker-compose down`
- PostgreSQL data remains in the `postgres_data` Docker volume through restarts and shutdowns
- Qdrant data remains in the `qdrant_data` Docker volume and its REST port is bound to localhost
- Original documents remain in the `uploads_data` Docker volume until deleted
- After changing code or `.env`, repeat step 3

### Development and tests

- Follow [backend setup and tests](backend/README.md) for native Python development, migrations, and the separate test database
- Follow [frontend setup](frontend/README.md) for the Vite development server
- Backend tests cover chunking, embeddings, vector storage and search, conversation history, streaming, and cancellation with mocked Ollama responses
- Run frontend checks from the repository root:

```sh
cd frontend
npm ci
npm test
npm run build
```

### Docker host connection

- On Linux Docker Engine, if `host.docker.internal` does not resolve, add `extra_hosts: ["host.docker.internal:host-gateway"]` under the backend service or set `OLLAMA_BASE_URL` to a reachable address
- Ollama must listen on an interface reachable from Docker
- See [Ollama's host configuration](https://docs.ollama.com/faq#how-do-i-configure-ollama-server)

## Design decisions

### Local inference and streaming

- Ollama runs on the host so the application can use your installed model
- Nginx serves the Vue build and proxies `/api` to FastAPI, with response buffering disabled
- `POST /chat` uses SSE over a fetch request, which supports a JSON body and cancellation
- Ollama integration, chat orchestration, SSE handling, and SQL repositories live in separate backend modules
- `thinking` and `content` events carry text, `done` confirms the save, and `error` carries a safe error message
- Thinking stays in browser memory, while only completed user and assistant exchanges are committed to PostgreSQL

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue frontend
    participant Nginx
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Ollama

    User->>UI: Send a prompt
    UI->>Nginx: POST /api/chat with conversation_id and message
    Nginx->>API: POST /chat
    API->>DB: Read history and its version in a short transaction
    DB-->>API: Messages and updated_at
    Note over API,DB: Release the database connection before inference
    API->>Ollama: POST /api/chat with full context, think=true, stream=true
    loop Generated chunks
        Ollama-->>API: message.thinking or message.content
        API-->>Nginx: SSE thinking or content event
        Nginx-->>UI: Forward immediately
        UI-->>User: Update thinking section or Markdown answer
    end
    alt Generation succeeds
        Ollama-->>API: done=true
        API->>DB: Check history version and save both messages atomically
        DB-->>API: Commit
        API-->>Nginx: SSE done event
        Nginx-->>UI: done with assistant_message_id
        UI->>Nginx: Refresh saved conversation list and messages
        Nginx->>API: Forward refresh requests
        API->>DB: Read saved conversations and messages
        DB-->>API: Saved history
        API-->>Nginx: History JSON
        Nginx-->>UI: Refresh sidebar and messages
    else Generation fails
        Ollama-->>API: Error, timeout, or incomplete stream
        API-->>Nginx: SSE error event
        Nginx-->>UI: error event
        UI-->>User: Show incomplete output and retry
        Note over API,DB: Failed generation leaves history unchanged
    else User stops before commit
        User->>UI: Stop or switch conversations
        UI->>Nginx: Abort the fetch request
        Nginx->>API: Disconnect
        API->>Ollama: Cancel request and close upstream stream
        Note over API,DB: Discard the unfinished exchange
    end
```

- A concurrent reply or deletion prevents an exchange from being saved with stale history
- If the connection drops after a commit, retry reloads history before deciding whether to resend

### Saved conversations

- UUIDs identify conversations and messages, with indexes for conversation listing and chronological message reads
- PostgreSQL foreign keys delete a conversation's messages when the conversation is deleted
- Renaming updates the title without changing the history version, so it can happen during generation
- Browser storage remembers the selected conversation ID, while PostgreSQL holds the saved messages

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue frontend
    participant API as FastAPI
    participant DB as PostgreSQL

    UI->>API: GET /conversations on page load
    API->>DB: List conversations by updated_at descending
    DB-->>API: Saved conversations
    API-->>UI: Populate sidebar
    opt Create a new chat
        User->>UI: New chat
        UI->>API: POST /conversations
        API->>DB: Insert conversation with a UUID
        DB-->>API: New conversation
        API-->>UI: Select the new chat
    end
    User->>UI: Select a conversation
    UI->>API: GET /conversations/{id}/messages
    API->>DB: Read messages by created_at and id
    DB-->>API: Ordered messages
    API-->>UI: Display saved history
    alt Rename
        User->>UI: Edit the title and save
        UI->>API: PATCH /conversations/{id} with title
        API->>DB: Update title only
        DB-->>API: Renamed conversation
        API-->>UI: Update sidebar and header
    else Delete
        User->>UI: Delete the conversation
        UI->>API: DELETE /conversations/{id}
        API->>DB: Delete conversation and cascade to messages
        DB-->>API: Deleted
        API-->>UI: 204 No Content
    end
```

### Database access and migrations

- An asyncpg pool is opened and closed through FastAPI's application lifespan
- Repositories use parameterized SQL and keep database operations out of chat and chunking logic
- Versioned files in [`backend/migrations`](backend/migrations) are applied in order by [`app.migrate`](backend/app/migrate.py)
- `schema_migrations` records versions and checksums, and an advisory lock prevents concurrent migration runs
- Each migration runs in a transaction, and the schema validation migration checks existing columns, constraints, and indexes
- Add changes as new numbered SQL files and keep applied files unchanged

```mermaid
sequenceDiagram
    participant Startup as Backend startup
    participant Runner as SQL migration runner
    participant DB as PostgreSQL
    participant API as FastAPI

    Note over Startup,DB: Compose waits for PostgreSQL to be healthy
    Startup->>Runner: python -m app.migrate
    Runner->>DB: Acquire advisory lock
    Runner->>DB: Read schema_migrations
    DB-->>Runner: Applied versions and checksums
    Runner->>Runner: Check applied files against migration history
    Note over Runner,DB: A failure rolls back the current migration and stops startup
    loop Pending SQL files in version order
        Runner->>DB: Begin transaction and execute SQL
        Runner->>DB: Record version and checksum
        DB-->>Runner: Commit
    end
    Runner->>DB: Release advisory lock
    Runner-->>Startup: Success
    Startup->>API: Start Uvicorn
```

### Document text chunking

- [`chunk_text`](backend/app/chunking.py) accepts text already extracted by its caller
- `RecursiveCharacterTextSplitter` comes from the standalone `langchain-text-splitters` package
- Defaults are 1000 characters per chunk and a target overlap of 200, configurable through keyword arguments
- Settings require `chunk_size > 0` and `0 <= chunk_overlap < chunk_size`
- Natural paragraph and word boundaries can produce less overlap than the target
- Results preserve document order, an optional document UUID, zero-based chunk indices, and independently copied metadata
- Empty text returns an empty list, while invalid text types or settings raise clear errors

```mermaid
sequenceDiagram
    participant Caller as Backend caller
    participant Chunker as chunk_text
    participant Splitter as RecursiveCharacterTextSplitter

    Caller->>Chunker: Text, document_id, metadata, and settings
    Chunker->>Chunker: Validate text type, chunk_size, and chunk_overlap
    alt Invalid input or configuration
        Chunker-->>Caller: TypeError or ValueError
    else Empty or whitespace-only text
        Chunker-->>Caller: Empty list
    else Valid text
        Chunker->>Splitter: Configure size and target overlap
        Chunker->>Splitter: split_text(text)
        Splitter-->>Chunker: Ordered text fragments
        loop Each fragment
            Chunker->>Chunker: Attach document_id and chunk_index, copy metadata
        end
        Chunker-->>Caller: Ordered list of TextChunk records
    end
```

### Document embeddings and search

- `VectorService` reuses the existing Ollama embedding client for both documents and search queries
- Qdrant runs as a separate Compose service pinned to `v1.20.0`, with an asynchronous backend client
- The collection uses cosine similarity and takes its vector size from actual embedding output
- Existing dimensions, distance, and embedding model must match, otherwise the operation fails without recreating the collection
- Use a new `QDRANT_COLLECTION` when changing embedding models
- Points preserve chunk text, document UUID, chunk index, and metadata such as filename
- Point UUIDs derive from document UUID and chunk index, so retrying the same chunks safely upserts them
- Batch failures report confirmed point IDs and raise an error, allowing the caller to retry the same chunks
- Search supports `QDRANT_TOP_K` and optional document filtering, while deletion always requires a document UUID
- Semantic search remains an internal backend service with no public vector endpoint or chat prompt augmentation

```mermaid
sequenceDiagram
    participant Caller as Backend caller
    participant Service as VectorService
    participant Ollama as Ollama embeddinggemma
    participant Repo as VectorRepository
    participant Qdrant

    Caller->>Service: Store ordered document chunks and metadata
    Service->>Ollama: POST /api/embed in batches
    Ollama-->>Service: Ordered embedding vectors
    Service->>Repo: Chunks paired with vectors and model name
    Repo->>Qdrant: Create collection if missing, validate size, cosine, and model
    Repo->>Qdrant: Upsert point batches and wait for completion
    Qdrant-->>Repo: Writes completed
    Repo-->>Service: Stable chunk UUIDs
    Service-->>Caller: Stored chunk UUIDs
    Caller->>Service: Search query, Top-K, optional document UUID
    Service->>Ollama: Embed query with the same model
    Ollama-->>Service: Query vector
    Service->>Repo: Query vector and optional document filter
    Repo->>Qdrant: Validate collection and search by cosine similarity
    Qdrant-->>Repo: Ranked points and payloads
    Repo-->>Service: Chunk text, scores, and metadata
    Service-->>Caller: Search results
```

### Document ingestion

- `POST /documents` accepts one multipart `file` and returns `202 Accepted` after saving its original and metadata
- `GET /documents` lists uploads and `GET /documents/{id}` returns the current status
- Processing runs one document at a time through `pending`, `processing`, then `completed` or `failed`
- PyMuPDF extracts PDF text in a worker process, and text files support UTF-8 or BOM-marked UTF-16
- PDFs must contain readable text, with limits of 1000 pages and 2 million extracted characters
- Chunking, embeddings, and Qdrant indexing reuse the existing services
- A document becomes completed only after every vector batch succeeds
- Processing failures remove partial vectors when possible, retain the tracked original, and show an error
- `DELETE /documents/{id}` cancels processing and removes vectors, the original file, and metadata
- Failed cleanup keeps a failed record so deletion can be retried
- Background tasks run inside one FastAPI worker and are not durable across server restarts
- Startup marks interrupted jobs failed and attempts vector cleanup, delete and upload again to retry ingestion
- Compose persists originals in `uploads_data`, while native development can set `UPLOAD_DIR`

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue Documents
    participant API as FastAPI
    participant Files as Local upload volume
    participant DB as PostgreSQL
    participant Job as In-process task
    participant Ollama
    participant Qdrant

    User->>UI: Choose a document and upload
    UI->>API: POST /documents with multipart file
    API->>Files: Validate and save with a generated filename
    API->>DB: Insert pending document metadata
    API->>Job: Schedule ingestion
    API-->>UI: 202 Accepted with document ID
    Job->>DB: Mark processing
    Job->>Files: Extract text in a worker process, then split into chunks
    Job->>Ollama: Embed ordered chunks with embeddinggemma
    Ollama-->>Job: Embedding vectors
    Job->>Qdrant: Upsert chunk vectors, text, and metadata
    alt All writes succeed
        Qdrant-->>Job: Writes completed
        Job->>DB: Mark completed with chunk count
    else Extraction, embedding, or indexing fails
        Job->>Qdrant: Remove partial vectors when possible
        Job->>DB: Mark failed with a safe error
    end
    loop While pending or processing
        UI->>API: GET /documents
        API->>DB: Read document status
        DB-->>API: Current status
        API-->>UI: Update document list
    end
    User->>UI: Delete document
    UI->>API: DELETE /documents/{id}
    API->>Job: Cancel and wait for active ingestion
    API->>Qdrant: Delete only this document's vectors
    API->>Files: Remove original file
    API->>DB: Remove document metadata after cleanup succeeds
    API-->>UI: 204 No Content
```
