# Local LLM Chat

- Vue 3 frontend and FastAPI backend
- Ollama with `qwen3:4b`
- PostgreSQL conversation history
- Create, reopen, rename, and delete chats from the sidebar
- Each prompt includes the selected conversation's previous messages
- Assistant replies display Markdown formatting, tables, and code blocks
- Thinking and answers stream live, with a collapsible thinking section and a Stop button
- Switching conversations cancels the active generation

## 1. Start Ollama

- Install Ollama and Docker Compose v2, then start Docker
- Start Ollama in a terminal if its app or service is not already running:

```sh
ollama serve
```

- Keep Ollama running
- In a second terminal, download the model and optionally try it:

```sh
ollama pull qwen3:4b
ollama run qwen3:4b
```

- Type `/bye` to exit the model's CLI chat
- The backend uses the running Ollama server, so the CLI chat can be closed

## 2. Configure the project

- Edit the root `.env`, or copy [`.env.example`](.env.example) if it is missing
- Set available host ports and database credentials:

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
```

- Choose available host ports
- Docker Compose supplies the backend's internal database address automatically
- `host.docker.internal` reaches host Ollama from Docker Desktop
- Native development uses `http://localhost:11434` instead

## 3. Start everything

- Run this single command from the repository root:

```sh
docker-compose up --build -d
```

- Compose starts PostgreSQL and waits until it is ready
- The backend applies SQL migrations, then starts FastAPI
- The frontend starts after the backend is ready
- Migrations run automatically whenever the backend starts
- Ollama runs separately on your host and should already be running from step 1

- If your installation uses the Docker Compose plugin, use `docker compose up --build -d`

## 4. Open the application

- Chat: http://localhost:3000
- API docs: http://localhost:8000/docs

- Use your configured ports if they differ

## Data flow

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue frontend
    participant Nginx as Nginx
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Ollama as Ollama / qwen3:4b

    User->>UI: Open a conversation
    UI->>Nginx: GET /api/conversations/{id}/messages
    Nginx->>API: GET /conversations/{id}/messages
    API->>DB: Read messages in chronological order
    DB-->>API: Saved messages
    API-->>Nginx: Messages JSON
    Nginx-->>UI: Messages JSON
    User->>UI: Send a prompt
    UI->>Nginx: POST /api/chat with conversation_id and message
    Nginx->>API: POST /chat with same JSON body
    API->>DB: Read conversation and previous messages
    DB-->>API: History and updated_at
    Note over API,DB: Database transaction ends before inference
    API->>Ollama: Async POST /api/chat with full context, think=true, stream=true
    loop Each generated chunk
        Ollama-->>API: message.thinking or message.content
        API-->>Nginx: SSE thinking or content event
        Nginx-->>UI: Forward event immediately
        UI-->>User: Update thinking section or Markdown answer
    end
    alt Inference succeeds
        Ollama-->>API: done=true
        API->>DB: Check conversation version and save both messages atomically
        Note over API,DB: Update title and updated_at in the same transaction
        DB-->>API: Commit
        API-->>Nginx: SSE done event with saved assistant message ID
        Nginx-->>UI: done event
        UI-->>User: Finish response and refresh saved history
    else Ollama fails
        Ollama-->>API: Connection, timeout, or response error
        API-->>Nginx: SSE error event with a safe message
        Nginx-->>UI: error event
        UI-->>User: Mark partial output as incomplete and show retry
        Note over API,DB: Neither message is saved
    else User stops or leaves the conversation
        UI-->>Nginx: Abort the fetch request
        Nginx-->>API: Disconnect
        API-->>Ollama: Close upstream HTTP stream
        Note over API,DB: No partial exchange is saved
    end
```

- Conversation and message IDs use UUIDs
- Chats are listed by their latest update
- Deleting a chat also deletes its messages
- Only successfully completed exchanges are saved, and thinking text stays in memory until the conversation is reloaded
- If another request changes or deletes a chat during inference, the pending exchange is rejected rather than saved with stale context

## Manage and update

```sh
docker-compose ps
docker-compose logs -f
docker-compose down
```

- These are optional management commands
- PostgreSQL data stays in the `postgres_data` Docker volume through restarts and `docker-compose down`
- After changing code or `.env`, run `docker-compose up --build -d` again
- Existing migrations are skipped automatically
- Versioned SQL files live in `backend/migrations` and are tracked with checksums in `schema_migrations`
- Add schema changes as new numbered `.sql` files without editing migrations that have already run

- For development outside Docker, see [backend setup](backend/README.md) and [frontend setup](frontend/README.md)

## Tests

- Backend tests use a separate PostgreSQL database and mocked Ollama responses
- Setup and commands are in [backend/README.md](backend/README.md)

```sh
cd frontend
npm ci
npm test
npm run build
```

## Docker host connection

- If `host.docker.internal` does not resolve on Linux Docker Engine, add `extra_hosts: ["host.docker.internal:host-gateway"]` under the backend service, or set `OLLAMA_BASE_URL` to a reachable address
- Ollama must listen on an interface reachable from Docker
- See [Ollama's host configuration](https://docs.ollama.com/faq#how-do-i-configure-ollama-server)
