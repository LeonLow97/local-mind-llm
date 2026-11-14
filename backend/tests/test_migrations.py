import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import asyncpg

from app.migrate import MIGRATIONS_DIRECTORY, MigrationError, apply_migrations, load_migrations


class DatabaseMigrationTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.url = os.getenv(
            "TEST_DATABASE_URL", "postgresql://llm:llm_local@localhost:5432/llm_chat_test"
        )
        self.connection = await asyncpg.connect(self.url)
        self.addAsyncCleanup(self.connection.close)
        # Only generated identifiers are interpolated. All values use parameters.
        self.schema = f"test_migrations_{uuid4().hex}"
        await self.connection.execute(f'CREATE SCHEMA "{self.schema}"')
        self.addAsyncCleanup(self.drop_schema)
        await self.connection.execute("SELECT set_config('search_path', $1, false)", self.schema)

    async def drop_schema(self) -> None:
        await self.connection.execute(f'DROP SCHEMA "{self.schema}" CASCADE')


class MigrationRunnerTests(DatabaseMigrationTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.directory = Path(self.temporary_directory.name)
        # Runner tests own their complete migration history, independent of the app.
        self.write_migration("0001_initial.sql", "CREATE TABLE runner_state (value TEXT NOT NULL);")

    def write_migration(self, name: str, sql: str) -> Path:
        path = self.directory / name
        path.write_text(sql, encoding="utf-8")
        return path

    async def test_repeated_run_preserves_migration_history(self) -> None:
        await apply_migrations(self.connection, self.directory)
        first = await self.connection.fetch("SELECT * FROM schema_migrations ORDER BY version")
        await apply_migrations(self.connection, self.directory)
        self.assertEqual(await self.connection.fetch("SELECT * FROM schema_migrations ORDER BY version"), first)
        self.assertEqual([row["version"] for row in first], [1])
        self.assertEqual(len(first[0]["checksum"]), 64)

    async def test_migrations_apply_in_order(self) -> None:
        self.write_migration("0003_seed.sql", "INSERT INTO migration_order (value) VALUES ('third');")
        self.write_migration("0002_table.sql", "CREATE TABLE migration_order (value TEXT NOT NULL);")
        await apply_migrations(self.connection, self.directory)
        self.assertEqual(await self.connection.fetchval("SELECT value FROM migration_order"), "third")
        self.assertEqual(await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), 3)

    async def test_failed_migration_rolls_back_and_can_be_retried(self) -> None:
        self.write_migration(
            "0002_failure.sql", "CREATE TABLE rolled_back (id INTEGER); SELECT * FROM nonexistent_table;"
        )
        with self.assertRaises(asyncpg.UndefinedTableError):
            await apply_migrations(self.connection, self.directory)
        self.assertIsNone(await self.connection.fetchval("SELECT to_regclass('rolled_back')"))
        self.assertEqual(await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), 1)
        self.write_migration("0002_failure.sql", "CREATE TABLE rolled_back (id INTEGER);")
        await apply_migrations(self.connection, self.directory)
        self.assertEqual(await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), 2)

    async def test_changed_or_missing_applied_migration_is_rejected(self) -> None:
        await apply_migrations(self.connection, self.directory)
        path = self.directory / "0001_initial.sql"
        original = path.read_text()
        path.write_text(original + "\n-- changed\n")
        with self.assertRaises(MigrationError):
            await apply_migrations(self.connection, self.directory)
        path.write_text(original)
        self.write_migration("0002_next.sql", "SELECT 1;")
        await apply_migrations(self.connection, self.directory)
        path.unlink()
        with self.assertRaises(MigrationError):
            await apply_migrations(self.connection, self.directory)

    async def test_migration_cannot_be_inserted_before_applied_version(self) -> None:
        self.write_migration("0003_later.sql", "SELECT 1;")
        await apply_migrations(self.connection, self.directory)
        self.write_migration("0002_late_addition.sql", "SELECT 1;")
        with self.assertRaises(MigrationError):
            await apply_migrations(self.connection, self.directory)

    async def test_duplicate_and_invalid_versions_are_rejected(self) -> None:
        duplicate = self.write_migration("0001_duplicate.sql", "SELECT 1;")
        with self.assertRaises(MigrationError):
            await apply_migrations(self.connection, self.directory)
        duplicate.unlink()
        self.write_migration("unversioned.sql", "SELECT 1;")
        with self.assertRaises(MigrationError):
            await apply_migrations(self.connection, self.directory)

    async def test_concurrent_runners_apply_each_migration_once(self) -> None:
        self.write_migration(
            "0002_once.sql",
            "CREATE TABLE migration_once (id INTEGER PRIMARY KEY); "
            "SELECT pg_sleep(0.1); INSERT INTO migration_once (id) VALUES (1);",
        )
        second = await asyncpg.connect(self.url)
        self.addAsyncCleanup(second.close)
        await second.execute("SELECT set_config('search_path', $1, false)", self.schema)
        await asyncio.gather(
            apply_migrations(self.connection, self.directory), apply_migrations(second, self.directory)
        )
        self.assertEqual(await self.connection.fetchval("SELECT count(*) FROM migration_once"), 1)
        self.assertEqual(await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), 2)


class ApplicationMigrationTests(DatabaseMigrationTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.migrations = load_migrations(MIGRATIONS_DIRECTORY)
        self.initial_sql = self.migrations[0].sql

    async def saved_data(self) -> tuple[list[asyncpg.Record], list[asyncpg.Record]]:
        conversations = await self.connection.fetch(
            "SELECT id, title, created_at, updated_at FROM conversations ORDER BY id"
        )
        messages = await self.connection.fetch(
            "SELECT id, conversation_id, role, content, created_at FROM messages ORDER BY id"
        )
        return conversations, messages

    async def create_existing_schema(self, sql: str | None = None) -> None:
        # The original schema predates the migration journal and remains immutable.
        await self.connection.execute(sql if sql is not None else self.initial_sql)
        conversation_id = uuid4()
        await self.connection.execute(
            "INSERT INTO conversations (id, title) VALUES ($1, $2)", conversation_id, "Existing chat"
        )
        await self.connection.execute(
            "INSERT INTO messages (id, conversation_id, role, content) VALUES ($1, $2, $3, $4)",
            uuid4(), conversation_id, "user", "Existing message",
        )

    async def assert_schema_rejected(self, error: str) -> None:
        before = await self.saved_data()
        with self.assertRaisesRegex(asyncpg.CheckViolationError, error):
            await apply_migrations(self.connection)
        self.assertEqual(await self.saved_data(), before)
        applied = await self.connection.fetch("SELECT name FROM schema_migrations ORDER BY version")
        # Only the unchanged initial migration can be recorded. Validation failed.
        self.assertEqual([row["name"] for row in applied], [self.migrations[0].name])

    async def test_fresh_application_schema_and_repeated_run(self) -> None:
        await apply_migrations(self.connection)
        first = await self.connection.fetch("SELECT * FROM schema_migrations ORDER BY version")
        self.assertEqual(
            [(row["version"], row["name"], row["checksum"]) for row in first],
            [(migration.version, migration.name, migration.checksum) for migration in self.migrations],
        )
        await apply_migrations(self.connection)
        self.assertEqual(await self.connection.fetch("SELECT * FROM schema_migrations ORDER BY version"), first)
        conversation_id = uuid4()
        await self.connection.execute(
            "INSERT INTO conversations (id, title) VALUES ($1, $2)", conversation_id, "Saved"
        )
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.connection.execute(
                "INSERT INTO messages (id, conversation_id, role, content) VALUES ($1, $2, $3, $4)",
                uuid4(), conversation_id, "system", "Invalid role",
            )
        with self.assertRaises(asyncpg.ForeignKeyViolationError):
            await self.connection.execute(
                "INSERT INTO messages (id, conversation_id, role, content) VALUES ($1, $2, $3, $4)",
                uuid4(), uuid4(), "user", "Missing conversation",
            )

    async def test_existing_schema_and_data_are_preserved(self) -> None:
        await self.create_existing_schema()
        before = await self.saved_data()
        await apply_migrations(self.connection)
        self.assertEqual(await self.saved_data(), before)

    async def test_missing_cascade_is_rejected_without_changing_data(self) -> None:
        await self.create_existing_schema(self.initial_sql.replace(" ON DELETE CASCADE", ""))
        await self.assert_schema_rejected("Incompatible conversation schema: constraint")

    async def test_missing_primary_key_is_rejected(self) -> None:
        await self.create_existing_schema()
        await self.connection.execute("ALTER TABLE messages DROP CONSTRAINT messages_pkey")
        await self.assert_schema_rejected("Incompatible conversation schema: constraint")

    async def test_incompatible_role_constraint_is_rejected(self) -> None:
        await self.create_existing_schema(self.initial_sql.replace(
            "CHECK (role IN ('user', 'assistant'))", "CHECK (role IN ('user', 'assistant', 'system'))"
        ))
        await self.assert_schema_rejected("Incompatible conversation schema: constraint")

    async def test_incompatible_column_type_is_rejected(self) -> None:
        await self.create_existing_schema(self.initial_sql.replace("role VARCHAR(10)", "role VARCHAR(20)"))
        await self.assert_schema_rejected("Incompatible conversation schema: column messages.role")

    async def test_nullable_content_is_rejected(self) -> None:
        await self.create_existing_schema(self.initial_sql.replace("content TEXT NOT NULL", "content TEXT"))
        await self.assert_schema_rejected("Incompatible conversation schema: column messages.content")

    async def test_incompatible_index_is_rejected(self) -> None:
        await self.create_existing_schema(self.initial_sql.replace("updated_at DESC, id", "updated_at ASC, id"))
        await self.assert_schema_rejected("Incompatible conversation schema: index ix_conversations_updated_at")

    async def test_upgrade_from_recorded_initial_migration_is_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, self.migrations[0].name).write_text(self.initial_sql)
            await apply_migrations(self.connection, Path(directory))
        await self.connection.execute("""
            ALTER TABLE messages DROP CONSTRAINT messages_conversation_id_fkey;
            ALTER TABLE messages ADD CONSTRAINT messages_conversation_id_fkey
                FOREIGN KEY (conversation_id) REFERENCES conversations (id);
        """)
        await self.assert_schema_rejected("Incompatible conversation schema: constraint")
        await self.connection.execute("""
            ALTER TABLE messages DROP CONSTRAINT messages_conversation_id_fkey;
            ALTER TABLE messages ADD CONSTRAINT messages_conversation_id_fkey
                FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE;
        """)
        await apply_migrations(self.connection)
        self.assertEqual(
            await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), len(self.migrations)
        )

    async def test_new_application_migration_applies_without_fixture_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for migration in MIGRATIONS_DIRECTORY.glob("*.sql"):
                shutil.copy(migration, path)
            await apply_migrations(self.connection, path)
            next_version = max(migration.version for migration in self.migrations) + 1
            Path(path, f"{next_version:04d}_test_future.sql").write_text(
                "ALTER TABLE conversations ADD COLUMN test_future_migration_note TEXT;"
            )
            await apply_migrations(self.connection, path)
            await apply_migrations(self.connection, path)
            self.assertEqual(
                await self.connection.fetchval("SELECT count(*) FROM schema_migrations"), len(self.migrations) + 1
            )
            await self.connection.execute("SELECT test_future_migration_note FROM conversations")
