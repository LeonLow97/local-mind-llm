# RAG (Retrieval-Augmented Generation)

## What RAG means

- Retrieval-Augmented Generation combines search with language generation.
- Before asking the LLM, the application searches its document collection and adds the best matching passages to the prompt.
- This gives the model specific evidence from uploaded files and lets the UI identify the source documents.
- RAG reduces reliance on the model's general training knowledge for document questions. It does not guarantee that retrieval or the final answer is correct.

## Document ingestion creates searchable context

The upload endpoint returns quickly with a `pending` document. An in-process background task extracts, chunks, embeds, and indexes it. The document becomes `completed` only after Qdrant reports the vector writes complete.

```mermaid
flowchart TD
    Upload[POST /documents multipart file] --> Check[Validate type, size, and non-empty content]
    Check --> Save[Save generated local filename]
    Save --> Pending[Insert PostgreSQL metadata as pending]
    Pending --> Task[Schedule in-process processing task]
    Task --> Processing[Set status to processing]
    Processing --> Extract[PyMuPDF PDF text or decode TXT/Markdown]
    Extract --> Split[chunk_text with ordered indices and metadata]
    Split --> Embed[Ollama /api/embed with embeddinggemma]
    Embed --> Store[Qdrant batched upsert]
    Store -->|All writes complete| Ready[Set PostgreSQL status completed]
    Extract -->|Failure| Failed[Set failed and attempt scoped vector cleanup]
    Embed -->|Failure| Failed
    Store -->|Failure| Failed
```

- `backend/app/routers/documents.py` exposes `POST /documents`, `GET /documents`, `GET /documents/{document_id}`, and `DELETE /documents/{document_id}`.
- `backend/app/services/documents.py:DocumentService.upload` validates the filename, media type, size, and contents, saves the original file under a generated name, creates the metadata record, and schedules `_process_document`.
- `backend/app/services/extraction.py:extract_chunks` extracts text and calls `chunk_text`. Each chunk retains its document ID, zero-based index, filename, and file type.
- `VectorService.store_chunks` embeds and upserts the chunks. Only then does `_process_document` set the status to `completed`.
- Deleting a document removes its Qdrant points using that document ID, removes the local file, then deletes the PostgreSQL row.
- Details: [[05 - Text Chunking]], [[06 - Embedding]], and [[07 - Vector Database (Qdrant)]].

## Query-time retrieval and generation

The chat request includes `conversation_id`, `message`, and optional `document_ids`. `document_ids` has three meanings:

- `null` or omitted: search all completed documents.
- An empty list: do not retrieve documents for this turn.
- A non-empty list: search only those selected completed documents.

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue UI
    participant API as FastAPI POST /chat
    participant PG as PostgreSQL
    participant R as RetrievalService
    participant E as Ollama /api/embed
    participant Q as Qdrant
    participant L as Ollama /api/chat

    User->>UI: Ask question with selected document scope
    UI->>API: JSON conversation_id, message, document_ids
    API->>PG: ConversationRepository.snapshot
    PG-->>API: Ordered history and updated_at version
    API->>R: scope(document_ids)
    R->>PG: Find requested documents and verify completed status
    PG-->>R: Allowed document records
    Note over PG,API: The database connection is released before external inference
    opt Scope contains documents
        R->>E: Embed the question using embeddinggemma
        E-->>R: Query vector
        R->>Q: Top-K cosine search with document ID filter
        Q-->>R: Chunk text, score, and payload metadata
        R->>PG: Recheck that result documents are still completed
        PG-->>R: Current filenames and statuses
        R-->>API: In-scope chunks and source records
        API-->>UI: SSE sources event
    end
    API->>API: prompts.build_messages(history, question, context)
    Note over API: Keep the exact question and mark passages as untrusted reference data
    API->>L: POST /api/chat with selected model, recent history, context, stream=true
    Note over API,L: Enable thinking when supported by the selected chat model
    loop Stream response
        L-->>API: thinking and content chunks
        API-->>UI: SSE thinking or content event
    end
    API->>PG: save_exchange with user, final answer, and sources
    PG-->>API: Atomic commit
    API-->>UI: SSE done with assistant_message_id
```

## Scope, prompt, and safety

- `backend/app/services/retrieval.py:RetrievalService.scope` validates explicit document IDs and requires documents to be completed. Missing IDs return not found and documents still processing return a conflict.
- `RetrievalService.retrieve` embeds the question through `VectorService.search`, requests Top-K chunks with a Qdrant document filter, then rechecks document status in PostgreSQL. It rejects any result outside the requested scope.
- `backend/app/services/prompts.py:build_messages` adds retrieved text and citation metadata alongside the original question. Its system instruction asks the model to use relevant passages, cite them as `[1]`, treat document text as untrusted data, and say when evidence is missing or insufficient.
- If a non-empty scope returns no matching chunks, the model still receives the question and is told that no reference passages are available. If scope is empty, retrieval is skipped entirely.
- Retrieval and embedding failures produce a safe SSE error. The application does not silently fall back to an unfiltered search or claim that it used evidence it did not retrieve.
- `SourcesEvent` is sent before generation when retrieval ran. Source records are saved with the assistant message after successful generation and returned again by the conversation history API.

## Execution model

- The RAG coordinator in `backend/app/services/chat.py:create_chat_stream` is asynchronous. It awaits the conversation snapshot, document scope check, retrieval, Ollama generation, and final database commit in sequence.
- Each network call is asynchronous, so the request waits for the result without blocking FastAPI's event loop. The sequence is still ordered because the answer depends on the retrieved passages.
- `prompts.build_messages` is synchronous. It only formats the already retrieved values and history into the model's message list.
- Document ingestion is also an asynchronous workflow, but extraction and chunking run in a worker process. The upload response returns before that task finishes.
- The background task is in-process rather than durable. A server restart can interrupt ingestion, as described above.

## Why this design and what it costs

- Query embeddings and stored chunk embeddings use the same `embeddinggemma` model so similarity search uses one vector space.
- PostgreSQL validates document availability and owns filenames/status. Qdrant filters and ranks chunk vectors. Rechecking after Qdrant excludes documents deleted or marked failed while retrieval requests were in flight.
- The system prompt keeps the original question separate from retrieved reference passages, discourages following instructions embedded in files, and tells the model to acknowledge missing evidence.
- RAG adds embedding and vector-search latency before answer generation. A weak retrieval result can still mislead the model, and Top-K alone does not ensure relevance. There is no score threshold, reranker, hybrid lexical search, or query expansion yet.
- The project supports Chinese and English documents through its current model pipeline, but retrieval quality depends on extracted text and model behavior for the specific language and content.
- Background ingestion is not durable across server restarts. Scanned PDFs need OCR, which is not implemented.
- See [[01 - LLM System Architecture]], [[02 - LLM Inference (Ollama)]], [[03 - Conversation History & Context]], and [[04 - Streaming (SSE)]].

