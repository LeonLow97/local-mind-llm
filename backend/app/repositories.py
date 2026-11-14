from datetime import datetime, timedelta
from uuid import UUID, uuid4

import asyncpg

from .models import Conversation, Message, utc_now


class ConversationNotFound(Exception):
    pass


class ConversationChanged(Exception):
    pass


class ConversationRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def create(self, title: str) -> Conversation:
        now = utc_now()
        async with self.pool.acquire(timeout=5) as connection:
            row = await connection.fetchrow(
                """
                INSERT INTO conversations (id, title, created_at, updated_at)
                VALUES ($1, $2, $3, $3)
                RETURNING id, title, created_at, updated_at
                """,
                uuid4(), title, now,
            )
        return Conversation(**row)

    async def list_conversations(self) -> list[Conversation]:
        async with self.pool.acquire(timeout=5) as connection:
            rows = await connection.fetch(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations ORDER BY updated_at DESC, id
                """
            )
        return [Conversation(**row) for row in rows]

    async def rename(self, conversation_id: UUID, title: str) -> Conversation:
        # Keep the history version unchanged so renaming cannot cancel inference.
        async with self.pool.acquire(timeout=5) as connection:
            row = await connection.fetchrow(
                """
                UPDATE conversations SET title = $2 WHERE id = $1
                RETURNING id, title, created_at, updated_at
                """,
                conversation_id, title,
            )
        if row is None:
            raise ConversationNotFound
        return Conversation(**row)

    async def snapshot(self, conversation_id: UUID) -> tuple[Conversation, list[Message]]:
        async with self.pool.acquire(timeout=5) as connection, connection.transaction():
            # Writers also lock this row, so the version and history agree.
            row = await connection.fetchrow(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations WHERE id = $1 FOR UPDATE
                """,
                conversation_id,
            )
            if row is None:
                raise ConversationNotFound
            rows = await connection.fetch(
                """
                SELECT id, conversation_id, role, content, created_at
                FROM messages WHERE conversation_id = $1 ORDER BY created_at, id
                """,
                conversation_id,
            )
        return Conversation(**row), [Message(**message) for message in rows]

    async def delete(self, conversation_id: UUID) -> None:
        async with self.pool.acquire(timeout=5) as connection:
            deleted_id = await connection.fetchval(
                "DELETE FROM conversations WHERE id = $1 RETURNING id", conversation_id
            )
            if deleted_id is None:
                raise ConversationNotFound

    async def save_exchange(
        self, conversation_id: UUID, version: datetime, prompt: str, reply: str, first_message: bool
    ) -> UUID:
        assistant_id = uuid4()
        async with self.pool.acquire(timeout=5) as connection, connection.transaction():
            row = await connection.fetchrow(
                "SELECT title, updated_at FROM conversations WHERE id = $1 FOR UPDATE",
                conversation_id,
            )
            if row is None:
                raise ConversationNotFound
            if row["updated_at"] != version:
                raise ConversationChanged

            # Strictly increasing timestamps keep each user/assistant pair ordered.
            user_time = max(utc_now(), version + timedelta(microseconds=1))
            assistant_time = user_time + timedelta(microseconds=1)
            await connection.executemany(
                """
                INSERT INTO messages (id, conversation_id, role, content, created_at)
                VALUES ($1, $2, $3, $4, $5)
                """,
                [
                    (uuid4(), conversation_id, "user", prompt, user_time),
                    (assistant_id, conversation_id, "assistant", reply, assistant_time),
                ],
            )
            title = row["title"]
            if first_message and title == "New chat":
                title = " ".join(prompt.split())[:120]
            await connection.execute(
                "UPDATE conversations SET title = $2, updated_at = $3 WHERE id = $1",
                conversation_id, title, assistant_time,
            )
        return assistant_id
