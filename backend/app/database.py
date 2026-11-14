import os
from urllib.parse import quote

import asyncpg


def get_database_url() -> str:
    if url := os.getenv("DATABASE_URL"):
        # Accept connection URLs from earlier versions of the application.
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    user = quote(os.getenv("POSTGRES_USER", "llm"), safe="")
    password = quote(os.getenv("POSTGRES_PASSWORD", "llm_local"), safe="")
    host = os.getenv("POSTGRES_HOST", "localhost")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = int(os.getenv("POSTGRES_PORT", "5432"))
    database = quote(os.getenv("POSTGRES_DB", "llm_chat"), safe="")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


async def create_database_pool() -> asyncpg.Pool:
    return await asyncpg.create_pool(
        get_database_url(), min_size=1, max_size=10, timeout=5, command_timeout=30
    )
