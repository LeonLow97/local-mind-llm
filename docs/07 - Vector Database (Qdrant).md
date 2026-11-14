# Vector Database (Qdrant)

## What Qdrant does

- A vector database stores vectors with payload data and finds vectors near a query vector.
- In this project, Qdrant indexes document chunks. A search returns likely relevant passages, not a final answer.
- Ollama creates the vectors. Qdrant stores and searches them. The RAG layer decides which passages to send to the chat model.

## Collection and point layout

- The collection defaults to `document_embeddings`, configurable with `QDRANT_COLLECTION`.
- Collection initialization is lazy. `VectorRepository.ensure_collection` uses the embedding's actual dimension and configures cosine similarity.
- The collection metadata records the embedding model name. Existing collections are checked for vector type, dimension, distance, and model. Mismatches raise an error and are not silently recreated.
- Each point contains a stable UUIDv5 ID from `(document_id, chunk_index)`, a vector, and payload fields for original chunk `text`, `document_id`, `chunk_index`, metadata, and embedding model.
- Stable point IDs make retries of the same document chunks idempotent. Qdrant upserts wait for completion.
- `QDRANT_BATCH_SIZE` defaults to 64 points per write. `QDRANT_TOP_K` defaults to 5 results.

```mermaid
flowchart LR
    Pair[TextChunk plus embedding] --> Point[Qdrant point]
    Point --> ID[Stable UUIDv5 point ID]
    Point --> Vector[Dense vector]
    Point --> Payload[Payload: text, document_id, chunk_index, metadata, model]
    ID --> Collection[document_embeddings collection]
    Vector --> Collection
    Payload --> Collection
    Query[Question embedding] --> Search[Cosine Top-K search]
    Scope[Allowed document IDs] --> Filter[Qdrant document_id filter]
    Search --> Filter
    Filter --> Results[Ordered scored chunk payloads]
```

## Repository responsibilities

- `backend/app/repositories/vectors.py:VectorRepository` owns collection checks, Qdrant upsert, search, and document-scoped deletion.
- `backend/app/services/vectors.py:VectorService` connects embedding generation to repository methods.
- `backend/app/services/retrieval.py:RetrievalService` supplies allowed document IDs and turns search results into source records with authoritative filenames from PostgreSQL.
- `docker-compose.yml` runs the pinned `qdrant/qdrant:v1.20.0` image with persistent `qdrant_data`. `QDRANT_URL` defaults to `http://qdrant:6333` inside Compose. The REST port is bound to localhost using `QDRANT_PORT`.
- The original uploaded file is stored in the `uploads_data` volume, not in Qdrant.

## Execution model

- `VectorRepository` uses `AsyncQdrantClient`. Collection checks, upserts, searches, and deletes are awaited network operations.
- Point validation and payload construction are synchronous CPU work. `upsert` runs `_prepare_points` in a worker thread before it sends any batches.
- This keeps Qdrant network latency and larger point preparation from blocking the FastAPI event loop.

## Search and deletion

```mermaid
sequenceDiagram
    participant Retrieval as RetrievalService
    participant Embedding as Ollama embeddinggemma
    participant Service as VectorService
    participant Qdrant as AsyncQdrantClient

    Retrieval->>Service: search(question, document_ids)
    Service->>Embedding: Embed question with embed_text
    Embedding-->>Service: Query vector
    Service->>Qdrant: query_points(vector, limit=Top-K, filter=document_ids)
    Qdrant-->>Service: Payloads and cosine scores
    Service-->>Retrieval: SearchResult list
    Note over Retrieval,Qdrant: Document deletion uses a filter on one document_id and waits for completion
```

- Search can be scoped to a list of document UUIDs. Qdrant applies a `document_id` payload filter as part of the query.
- `delete_document` uses the same field as a filter and waits for the delete operation to complete, so it does not delete other documents' points.
- Each search result includes chunk text, score, document ID, chunk index, and metadata. Retrieval replaces the payload filename with the current filename from PostgreSQL.

## Failure handling and trade-offs

- Qdrant connection failures and invalid payloads become `VectorStoreError` rather than being treated as empty search results.
- A partially failed batch write reports completed IDs. Document ingestion attempts document-scoped cleanup and leaves the document failed if indexing did not complete.
- Cancelling an in-flight upsert waits for that request to finish before document cleanup begins. Closing an HTTP connection alone would not stop Qdrant from applying an already accepted write.
- Qdrant is separate from PostgreSQL so vector search can scale independently, but the application must coordinate both stores during ingestion and deletion.
- There is no reranking, relevance threshold, or automatic collection recreation. Top-K cosine neighbors may still be irrelevant. See [[08 - RAG]] for how empty or weak retrieval is handled in the prompt.

