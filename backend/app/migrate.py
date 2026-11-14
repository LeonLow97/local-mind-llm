"""Apply ordered SQL migrations with checksums and a PostgreSQL advisory lock."""

import asyncio
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from app.database import get_database_url


MIGRATIONS_DIRECTORY = Path(__file__).resolve().parent.parent / "migrations"
MIGRATION_LOCK = 0x4C4C4D43484154


class MigrationError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str


def load_migrations(directory: Path) -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = re.fullmatch(r"([0-9]{4})_[a-z][a-z0-9_]*\.sql", path.name)
        if match is None or int(match[1]) == 0:
            raise MigrationError(f"Invalid migration filename: {path.name}")
        content = path.read_bytes()
        if not content.strip():
            raise MigrationError(f"Empty migration: {path.name}")
        migrations.append(Migration(
            int(match[1]), path.name, content.decode("utf-8"), hashlib.sha256(content).hexdigest()
        ))
    if not migrations:
        raise MigrationError(f"No SQL migrations found in {directory}")
    if len({migration.version for migration in migrations}) != len(migrations):
        raise MigrationError("Migration versions must be unique")
    return migrations


async def apply_migrations(
    connection: asyncpg.Connection, directory: Path = MIGRATIONS_DIRECTORY
) -> None:
    migrations = load_migrations(directory)
    # A session lock serializes the entire run, including journal creation.
    await connection.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK)
    try:
        await connection.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version BIGINT PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        applied = await connection.fetch(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        )
        # Applied migrations must be an unchanged prefix of the local files.
        if len(applied) > len(migrations):
            raise MigrationError("Applied migration files are missing")
        for row, migration in zip(applied, migrations):
            if (row["version"], row["name"], row["checksum"]) != (
                migration.version, migration.name, migration.checksum
            ):
                raise MigrationError(f"Migration history does not match {migration.name}")

        for migration in migrations[len(applied):]:
            # PostgreSQL rolls back both the DDL and journal entry on failure.
            async with connection.transaction():
                await connection.execute(migration.sql)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, checksum) VALUES ($1, $2, $3)",
                    migration.version, migration.name, migration.checksum,
                )
            print(f"Applied {migration.name}", flush=True)
    finally:
        await connection.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK)


async def main() -> None:
    connection = await asyncpg.connect(get_database_url(), timeout=5)
    try:
        await apply_migrations(connection)
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
