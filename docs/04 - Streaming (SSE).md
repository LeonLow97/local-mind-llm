# Streaming (SSE)

## What SSE does here

- Server-Sent Events (SSE) is a text protocol for sending named events from a server to a client over an HTTP response.
- This app uses SSE so thinking text, answer text, retrieved sources, completion, and errors arrive as separate events.
- The request is made with `fetch`, not the browser `EventSource` API. This allows the frontend to send JSON in a `POST` body and pass an abort signal.

## Event flow

```mermaid
flowchart LR
    UI[frontend/src/api/chat.ts] -->|POST JSON /chat| API[FastAPI chat route]
    API -->|EventStreamResponse| Generator[stream_events]
    Generator -->|SSE sources, optional| UI
    Generator -->|SSE thinking chunks| UI
    Generator -->|SSE content chunks| UI
    Generator -->|SSE done after database commit| UI
    Generator -->|SSE error on failure| UI
    UI -->|AbortController| Generator
    Generator -->|Close async iterator| Ollama[Ollama upstream stream]
```

## Events and ordering

- `sources` is emitted when the turn searches a non-empty document scope. It can contain an empty list when search finds no matching chunks.
- `thinking` carries partial `message.thinking` text.
- Thinking is optional. Model switching preserves these event formats, and a model without thinking can begin directly with `content`.
- `content` carries partial `message.content` text and is rendered progressively as Markdown by the UI.
- `done` includes `assistant_message_id`. It is emitted only after the answer and source references are committed to PostgreSQL.
- `error` includes a safe message and status code. A failed stream never emits `done`.
- A successful turn can emit: `sources` if retrieval ran, any number of `thinking` and `content` events, then `done`.

## Implementation

- `backend/app/schemas.py` defines `ThinkingEvent`, `ContentEvent`, `SourcesEvent`, `DoneEvent`, and `ErrorEvent` as typed Pydantic event structures.
- `backend/app/services/chat.py:create_chat_stream` coordinates retrieval, prompt construction, Ollama output, persistence, and event production.
- `backend/app/streaming.py:encode_event` serializes an event as `event: <type>` and JSON `data:` lines.
- `stream_events` emits a connection comment and periodic keep-alives, checks for disconnects while waiting for the next event, and closes the generator during cleanup.
- `EventStreamResponse` sets `text/event-stream`, `Cache-Control: no-cache, no-transform`, and `X-Accel-Buffering: no`.
- `frontend/src/api/chat.ts:streamReply` parses the stream incrementally, validates event shapes, and rejects an incomplete stream that ends without `done`.
- `frontend/src/composables/useConversations.ts` handles stream events and cancellation. `frontend/src/components/ChatMessage.vue` separates thinking, Markdown answer, and source display.
- `ChatMessage.vue` batches Markdown rendering at 80 ms during generation and flushes the final answer immediately. `useCodeCopy.ts` handles clipboard actions and feedback cleanup.
- `ChatHistory.vue` observes content size changes and follows the latest output while the reader remains near the bottom. Scrolling up pauses automatic scrolling.
- `frontend/nginx.conf` disables proxy buffering for timely delivery.

## Execution model

- FastAPI emits events from asynchronous generators. The generator awaits retrieval and the Ollama stream, then yields each available event without collecting the full answer first.
- The frontend awaits `ReadableStreamDefaultReader.read()` inside a loop and parses each available event before reading more bytes.
- Both sides are asynchronous around network waits. This keeps the UI interactive and allows the backend to serve other work while Ollama generates a response.
- SSE itself is a one-way response stream. The browser sends cancellation separately with `AbortController`.

## Cancellation and failure behavior

1. The UI aborts its request when the user stops generation or changes conversation.
2. The backend detects a disconnected client while waiting for events.
3. `stream_events` cancels a pending event task and closes the event generator.
4. Closing the generator exits `httpx`'s Ollama streaming response context, which closes the upstream response.
5. Because `save_exchange` happens after the upstream stream completes and contains a non-empty answer, a cancelled or failed generation is not saved as a completed exchange.

There can still be partial text visible in the browser after cancellation. That temporary output is not a persisted answer. The UI marks it as stopped or incomplete.

## Trade-offs

- SSE reuses HTTP and works with the existing Nginx proxy. WebSockets are unnecessary for this one-way server-to-browser token flow.
- The frontend uses a custom parser because it needs a JSON `POST` request and abort support.
- The backend sends heartbeat comments to keep intermediaries from treating a slow model as an idle connection.
- The UI distinguishes initial model loading from thinking and writing. Chat's configurable 300-second upstream read timeout allows loading before the first token, while SSE heartbeats keep the browser connection active.
- See [[02 - LLM Inference (Ollama)]] for upstream NDJSON and [[03 - Conversation History & Context]] for when a turn becomes persistent.

