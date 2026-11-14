# Embedding

## What an embedding is

- An embedding is a numerical vector representing the meaning of a piece of text.
- Texts with related meaning can be close to each other in vector space even when they do not share exact words.
- This lets the chatbot find a document chunk for a question such as “What words did I learn?” even when the file uses different phrasing.

## How the repository generates vectors

- `backend/app/services/embeddings.py:embed_texts` calls Ollama's `POST /api/embed` endpoint through the shared `httpx.AsyncClient`.
- The default model is `embeddinggemma`, configured by `OLLAMA_EMBEDDING_MODEL`.
- Chunk inputs are sent in ordered batches. `EMBEDDING_BATCH_SIZE` defaults to 32.
- The request sets `truncate: false` so an oversized input is not silently shortened by Ollama.
- The service checks that each input has one non-empty numeric vector, values are finite, and dimensions are consistent across batches.
- `embed_text` handles one query. `embed_chunks` pairs each returned vector with the corresponding `TextChunk` in order.

```mermaid
sequenceDiagram
    participant Chunks as Ordered TextChunk list
    participant Service as embeddings.embed_chunks
    participant Client as Shared httpx client
    participant Ollama as Ollama /api/embed
    participant Vectors as Ordered EmbeddedChunk list

    Chunks->>Service: Chunk text and metadata
    Service->>Service: Split into configured input batches
    loop Each batch in order
        Service->>Client: POST model, input texts, truncate=false
        Client->>Ollama: /api/embed
        Ollama-->>Client: One vector per input
        Client-->>Service: Validate values, count, and dimensions
    end
    Service->>Vectors: Zip vectors to original chunks in order
```

## Why these choices

- Ollama keeps embedding inference local and reuses the HTTP client already used for chat.
- The same `embeddinggemma` model is used for document chunks and query text. Search vectors must share a compatible vector space.
- Batch requests reduce request overhead for documents with many chunks while preserving order.
- The code uses the Ollama HTTP API directly and does not add the Ollama SDK or full LangChain framework.
- `asyncio.to_thread` is used for response JSON decoding and vector validation so large numeric payloads do not block the event loop.

## Execution model

- `embed_texts`, `embed_text`, and `embed_chunks` are asynchronous. They await the Ollama HTTP requests and preserve the caller's input order across batches.
- Parsing and validating a large returned vector payload is CPU work. `embed_texts` runs that part in a worker thread with `asyncio.to_thread`.
- Pairing validated vectors to chunks is a short synchronous in-memory operation after the network calls finish.
- This split allows the event loop to handle other requests while waiting on Ollama and while large responses are checked.

## How it fits with Qdrant

- During ingestion, `VectorService.store_chunks` embeds and upserts one write batch at a time, so it does not retain all document vectors in memory. A later batch failure reports confirmed earlier point IDs and the document service attempts scoped cleanup.
- At query time, `VectorService.search` embeds the user's question with `embed_text` and searches Qdrant using that vector.
- `backend/app/repositories/vectors.py` discovers the actual vector dimension and checks it against the collection configuration.
- See [[05 - Text Chunking]], [[07 - Vector Database (Qdrant)]], and [[08 - RAG]].

## Failure cases and limits

- A stopped Ollama service, timeout, unsuccessful HTTP response, malformed body, wrong vector count, or inconsistent dimension raises a safe `EmbeddingError` or validation error.
- Changing the embedding model can change vector dimensions or vector meaning. The Qdrant collection records the model name and refuses a mismatch rather than mixing embeddings.
- Embeddings capture similarity, not exact truth. Retrieval quality depends on the model, language, text extraction, chunk size, and query phrasing.
- This project stores embeddings in Qdrant. It does not store them in PostgreSQL or expose a public embeddings endpoint.

