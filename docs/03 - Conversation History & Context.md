# Conversation History & Context

## What context means

- A prompt is the information the model sees for one generation.
- Conversation context is the relevant prior turns included with the current question.
- Persisted history lets a user reopen a conversation after a refresh and gives the model previous turns for follow-up questions.

## What is stored

- PostgreSQL stores `conversations` and `messages` with UUID identifiers and timestamps.
- `messages.role` is constrained to `user` or `assistant`.
- `message_sources` stores source metadata for assistant replies as JSONB. It does not store retrieved chunk text or model thinking.
- Conversation deletion cascades to its messages and source records. Document records and Qdrant chunks are separate.
- Ordered conversation history uses `created_at, id` so messages with matching timestamps remain deterministic.

The initial schema is in `backend/migrations/0001_conversations.sql`. `0004_message_sources.sql` adds saved source references. `backend/app/migrate.py` applies versioned SQL files in order, records checksums, and uses a PostgreSQL advisory lock to prevent concurrent migration runs.

## A chat turn, step by step

```mermaid
sequenceDiagram
    participant API as FastAPI /chat
    participant Repo as ConversationRepository
    participant PG as PostgreSQL
    participant Model as Retrieval and Ollama

    API->>Repo: snapshot(conversation_id)
    Repo->>PG: Lock conversation row and read ordered messages
    PG-->>Repo: Conversation version and message history
    Repo-->>API: Snapshot
    Note over API,PG: Transaction and acquired connection are released here
    API->>Model: Retrieve context and generate response
    Model-->>API: Final answer and source records
    API->>Repo: save_exchange(version, question, answer, sources)
    Repo->>PG: Lock row, verify version, insert pair and sources
    PG-->>Repo: Commit or reject changed conversation
    Repo-->>API: Assistant message ID
```

- `backend/app/repositories/conversations.py` implements `ConversationRepository.snapshot` and `save_exchange` with parameterized `asyncpg` SQL.
- `snapshot` locks and reads the conversation row and messages in a short transaction. The database connection is released before embeddings, Qdrant, or Ollama are called.
- `backend/app/services/chat.py` requests a bounded snapshot of recent messages for inference. The messages API still returns the complete saved conversation.
- After successful generation, `save_exchange` locks the conversation and checks that its `updated_at` still matches the snapshot. If another exchange changed the conversation meanwhile, it rejects the stale result instead of appending it to the wrong history.
- It inserts the user and assistant messages and source JSON in one transaction, then advances `updated_at`. The first user message can also set the conversation title.

## Execution model

- Repository methods are asynchronous because `asyncpg` performs database network I/O without blocking the event loop.
- Statements inside each transaction execute in order and commit atomically. Each Python `await` yields control while PostgreSQL handles the operation.
- The snapshot transaction ends before retrieval or generation. The final transaction is opened only to verify the conversation version and save the completed exchange.
- `prompts.build_messages` is synchronous because it formats existing Python values without network or disk I/O.

## Context sent to Ollama

- `backend/app/services/prompts.py` builds the model's role-tagged messages.
- It starts with a system instruction, adds saved history in chronological order, then adds the current question.
- When retrieval finds document passages, the current user message contains those passages plus the original question. Prior assistant messages are history, not document evidence.
- If retrieval has no passages, the model is explicitly told that no reference passages are available.
- See [[02 - LLM Inference (Ollama)]] for the model request and [[08 - RAG]] for how source context is assembled.

## Design choices and limits

- Raw SQL with `asyncpg` avoids an ORM layer and makes transactions explicit. The cost is that schema changes and query mapping are maintained directly.
- The snapshot-and-commit pattern keeps database transactions short while preventing a stale response from silently corrupting a conversation.
- Model prompts include up to `CHAT_HISTORY_MAX_EXCHANGES=20` recent complete exchanges and `CHAT_HISTORY_MAX_CHARS=24000` history characters. Older turns remain in PostgreSQL. The current question and retrieved passages are not removed to make room for history.
- Character counts are a simple bound, rather than an exact token budget. Large current questions or retrieved passages can still exceed a model context window.
- A generation failure does not persist the new user message by itself. User and assistant messages are stored together only after a valid final answer is available.
- Source references are saved with the assistant message so the UI can show them again after reload. Deleting a document does not currently rewrite old conversation source metadata.
- There is no authentication because this is a single-user local application.

