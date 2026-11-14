# LLM Inference (Ollama)

## What inference means

- Inference is when a trained model uses an input prompt to produce an output.
- Here, Ollama runs locally and serves models with different jobs:
  - `qwen3:4b` and `deepseek-r1:8b` generate chat responses. The UI can select any installed completion-capable model.
  - `embeddinggemma` turns text into vectors for document search.
- This keeps model requests on the local machine rather than sending prompts to a hosted AI API.

## Chat request path

The model receives a list of role-tagged messages. The backend combines a system instruction, prior conversation messages, and the current question. If retrieval found passages, those are added to the current user message as reference data.

```mermaid
flowchart LR
    History[PostgreSQL conversation history] --> Build[build_messages]
    Question[Current user question] --> Build
    Context[Retrieved chunk text and citations] --> Build
    Build --> Messages[Role-tagged prompt messages]
    Selected[Validated chat model] --> Request
    Messages --> Request[POST /api/chat<br/>selected model<br/>thinking when supported<br/>stream true]
    Request --> NDJSON[Ollama newline-delimited JSON]
    NDJSON --> Think[message.thinking chunks]
    NDJSON --> Answer[message.content chunks]
    Think --> SSE[FastAPI SSE events]
    Answer --> SSE
```

## How this repository implements it

- `backend/app/services/ollama.py` defines `stream_reply(messages, client, model=..., think=...)`.
- It uses the shared `httpx.AsyncClient` and posts to `api/chat` on the configured `OLLAMA_BASE_URL`.
- The request uses the validated `model` from `POST /chat`. If omitted, `OLLAMA_MODEL` defaults to `qwen3:4b`.
- Both supported thinking models receive `think: true` and `stream: true`. Models without the thinking capability omit `think` and can stream answer content alone.
- Ollama returns newline-delimited JSON. `stream_reply` reads each line as it arrives and yields an `OllamaChunk` with separate `thinking` and `content` strings.
- `backend/app/services/chat.py` calls `stream_reply` with the messages created by `build_messages` in `backend/app/services/prompts.py`.
- `backend/app/main.py` owns the shared HTTP client's lifecycle. Its default timeout remains 120 seconds for other operations. Chat overrides the read timeout with `OLLAMA_CHAT_TIMEOUT_SECONDS=300` and keeps a 5-second connect timeout. `OLLAMA_BASE_URL` defaults to `http://localhost:11434` for native backend development.

## Model discovery and switching

- `backend/app/routers/models.py` exposes `GET /models` through `ModelService.list_models` in `backend/app/services/models.py`.
- `/api/tags` identifies installed models, `/api/ps` identifies loaded models, and `/api/show` supplies capabilities.
- Only models with the `completion` capability appear in `{models: [{name, installed, loaded}], default_model}`. Names alone cannot safely distinguish a chat model from an embedding model.
- `ModelService.validate` checks installation and capabilities again for every chat request. A removed model or embedding-only selection fails before SSE headers, without saving any messages.
- `frontend/src/composables/useModels.ts` loads the catalog, stores the selected name in localStorage, and preserves an unavailable selection until the user chooses a replacement.
- `frontend/src/components/ModelSelector.vue` displays a native accessible dropdown, loaded status, and refresh feedback. An unloaded installed model stays selectable.
- The UI freezes selection during generation and shows loading feedback until thinking or answer chunks arrive. It refreshes the catalog after generation or cancellation.
- Discovery uses asynchronous HTTP requests with short timeouts and a 25-second overall list deadline. Requests depend on preceding results, so they run in order while yielding the event loop during network waits.

```mermaid
sequenceDiagram
    participant UI as Vue model picker
    participant API as FastAPI GET /models
    participant Models as ModelService
    participant Ollama

    UI->>API: Fetch available models
    API->>Models: list_models
    Models->>Ollama: GET /api/tags
    Ollama-->>Models: Installed names
    Models->>Ollama: GET /api/ps
    Ollama-->>Models: Loaded names
    loop Each installed model
        Models->>Ollama: POST /api/show with model name
        Ollama-->>Models: Capabilities
    end
    Note over Models,Ollama: Metadata checks do not load or download models
    Models-->>UI: Installed chat models and loaded status
    UI->>UI: Restore saved selection or use backend default
    Note over UI,Models: POST /chat revalidates because installations can change
```

## Execution model

- `stream_reply` is asynchronous. It awaits the HTTP connection and then reads Ollama's response one line at a time with an asynchronous iterator.
- Each response packet is parsed and yielded before the model finishes. FastAPI can forward it while the backend continues waiting asynchronously for the next packet.
- The underlying network wait does not occupy the event loop. This matters because model generation can take many seconds and multiple users or background tasks may share the server.
- See [[04 - Streaming (SSE)]] for the browser and server event flow.

## Interaction and why each step happens

```mermaid
sequenceDiagram
    participant Chat as services.chat.create_chat_stream
    participant Prompt as prompts.build_messages
    participant Client as httpx.AsyncClient
    participant Ollama as Ollama /api/chat

    Chat->>Prompt: Provide history, exact question, retrieved context
    Prompt-->>Chat: System, history, and current user messages
    Chat->>Client: Start stream_reply with validated model and thinking capability
    Client->>Ollama: POST model, messages, optional think=true, stream=true
    Note over Client,Ollama: Streaming avoids waiting for the entire answer before UI updates
    loop One NDJSON packet at a time
        Ollama-->>Client: message.thinking and/or message.content
        Client-->>Chat: OllamaChunk
    end
    Ollama-->>Client: done=true
    Client-->>Chat: End iterator and close response
```

- The system message establishes how the assistant should answer and how it should treat document passages. It is defined in `backend/app/services/prompts.py`.
- Prior user and assistant messages preserve conversational context. The newest user message includes the current question.
- `think: true` allows Ollama to return separate thinking text. The UI can display it separately from the answer.
- `stream: true` lets the backend process partial results as the model produces them. This improves perceived responsiveness.

## Errors and trade-offs

- `stream_reply` maps connection errors, timeouts, bad HTTP responses, malformed packets, Ollama errors, and missing completion into safe `OllamaError` messages.
- The response is non-buffered at each layer. FastAPI sends partial events and Nginx has `proxy_buffering off` in `frontend/nginx.conf`.
- Thinking is shown in the browser but is not persisted in PostgreSQL. Only a successfully completed final answer is saved.
- The prompt includes recent complete exchanges within `CHAT_HISTORY_MAX_EXCHANGES` and `CHAT_HISTORY_MAX_CHARS`. These default to 20 exchanges and 24000 history characters. Older turns remain saved in PostgreSQL. There is no token-level counting or summarization.
- The default model and Ollama URL are configurable with `OLLAMA_MODEL` and `OLLAMA_BASE_URL`. A missing model or stopped Ollama service causes a request failure, not a substitute response.
- Loaded status is a snapshot. Ollama may unload a model later, including when another model needs memory. Loading can still occur after the picker showed Loaded.
- Switching models reuses saved user and assistant turns. It does not change `embeddinggemma`, query embeddings, or Qdrant collections.
- Ollama must expose capability metadata. Invalid or missing metadata produces a safe error rather than guessing which models support chat.
- See [[03 - Conversation History & Context]], [[04 - Streaming (SSE)]], and [[08 - RAG]].

