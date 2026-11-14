Prerequisites:

- Python 3.10+
- PostgreSQL
- Ollama with `qwen3:4b`

Start the database from the repository root:

```sh
docker-compose up -d postgres
```

Install dependencies, apply SQL migrations, and start the server:

```sh
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
set -a
source ../.env
set +a
export OLLAMA_BASE_URL=http://localhost:11434
python -m app.migrate
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Configuration:

- Database settings use `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB`
- `DATABASE_URL` optionally overrides them with a `postgresql://` URL
- Ollama defaults to `http://localhost:11434` and model `qwen3:4b`
- Database access uses an asyncpg connection pool and parameterized SQL in `app/repositories.py`
- Add schema changes using the next numbered `migrations/NNNN_description.sql` file, then run `python -m app.migrate`
- Migrations run in version order, with checksums recorded in `schema_migrations`
- Each migration runs in a transaction, and a database lock prevents concurrent migration runs
- Existing conversations are kept when upgrading, and Docker runs migrations automatically
- The schema validation migration rejects incompatible existing columns, constraints, and indexes before the backend starts
- `POST /chat` accepts `conversation_id` and `message` and returns `text/event-stream`
- `thinking` and `content` events carry `text`, while `done` carries the saved `assistant_message_id`
- `error` events carry a safe `message` and `status_code`, and validation errors before streaming use normal HTTP errors
- `done` is sent after the exchange is committed, with only the final answer saved

- Tests use a separate PostgreSQL database and mock Ollama
- Create the test database once from the repository root:

```sh
docker-compose exec postgres createdb -U llm llm_chat_test
```

Then, from `backend/` with the virtual environment active, install test dependencies and run migrations and tests:

```sh
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://llm:llm_local@localhost:5432/llm_chat_test
DATABASE_URL="$TEST_DATABASE_URL" python -m app.migrate
python -m unittest discover -s tests -v
```

- Use your configured credentials and port if they differ
- See the [root README](../README.md) for full Docker setup
