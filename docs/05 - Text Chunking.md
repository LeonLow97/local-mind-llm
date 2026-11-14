# Text Chunking

## What chunking is

- Chunking divides a long document into smaller, ordered text pieces.
- Embedding and retrieval operate on these pieces instead of one vector for an entire file.
- Smaller pieces make search results more focused. Overlap helps keep a thought that crosses a boundary available in both neighboring pieces.

## How this project splits text

`backend/app/services/chunking.py:chunk_text` uses `RecursiveCharacterTextSplitter` from `langchain-text-splitters` only. The defaults are:

- `chunk_size = 1000` characters
- `chunk_overlap = 200` characters
- zero-based `chunk_index` in original document order

The splitter prefers natural separator boundaries such as paragraphs and words. The overlap is a target, so a chunk can be shorter near a natural boundary. The service copies metadata onto each chunk and can attach the document UUID.

```mermaid
flowchart LR
    File[PDF, TXT, or Markdown] --> Extract[Extract plain text]
    Extract --> Validate{Text is non-empty?}
    Validate -->|No| Fail[Mark document failed]
    Validate -->|Yes| Split[RecursiveCharacterTextSplitter]
    Split --> A[Chunk 0<br/>text and metadata]
    Split --> B[Chunk 1<br/>200-character target overlap]
    Split --> C[Chunk N<br/>text and metadata]
    A --> Ordered[Ordered TextChunk list]
    B --> Ordered
    C --> Ordered
```

## Where it runs

- `backend/app/services/extraction.py:extract_text` extracts PDF text with PyMuPDF or decodes TXT/Markdown as UTF-8 or BOM-marked UTF-16.
- `extract_chunks` passes extracted text to `chunk_text` with the document ID and metadata such as filename and file type.
- `backend/app/services/documents.py:DocumentService._process_document` runs extraction and chunking in a process pool, then passes the resulting list to `VectorService.store_chunks`.
- `backend/app/services/embeddings.py:embed_chunks` preserves this list order when pairing each chunk with its embedding.
- See [[06 - Embedding]] and [[07 - Vector Database (Qdrant)]].

## Execution model

- `chunk_text` performs synchronous text processing. `extract_text` and `extract_chunks` also read local files synchronously, so ingestion runs them in a worker process.
- During ingestion, `DocumentService._process_document` runs `extract_chunks` in a `ProcessPoolExecutor` through `run_in_executor`. This keeps PDF parsing and text splitting off the event loop. PyMuPDF does not support multithreaded use, so the code uses a worker process.
- The surrounding upload and ingestion workflow is asynchronous. It awaits file operations, status updates, embeddings, and vector writes.

## Why recursive splitting

- Text is not divided at arbitrary fixed character positions when a useful separator is available.
- Character-based chunk sizing is simple and does not depend on the tokenizer of a specific chat model.
- A 200-character overlap can retain context across neighboring chunks without copying the whole document into every chunk.
- The service returns `[]` for empty or whitespace-only text and rejects invalid settings such as overlap greater than or equal to chunk size.

## Limits and improvements

- Character count is not token count. Actual prompt tokens vary by language and tokenizer.
- Large overlap increases duplicate text and storage. Very small chunks can lose context, while very large chunks can make search less precise.
- PDF extraction has no OCR. Scanned pages with no text fail ingestion.
- There is no heading-aware metadata or custom per-file chunk size. These could be added if search quality needs it.

