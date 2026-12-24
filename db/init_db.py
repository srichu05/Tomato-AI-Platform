"""Idempotent async schema initializer for Neon PostgreSQL + pgvector."""

import asyncio
from pathlib import Path
from typing import List

import asyncpg

from packages.shared.config import get_settings
from packages.shared.db import parse_asyncpg_dsn

EXPECTED_TABLES: List[str] = [
    "teams",
    "api_keys",
    "prompts",
    "prompt_versions",
    "eval_datasets",
    "eval_runs",
    "semantic_cache",
    "traces",
    "mock_orders",
]


async def init_db() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")

    schema_path = Path(__file__).with_name("schema.sql")
    sql = schema_path.read_text(encoding="utf-8")

    dsn, connect_kwargs = parse_asyncpg_dsn(settings.database_url)
    conn = await asyncpg.connect(dsn=dsn, timeout=15, **connect_kwargs)
    try:
        await conn.execute(sql)
        rows = await conn.fetch(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY($1::text[])
            ORDER BY table_name
            """,
            EXPECTED_TABLES,
        )
        found = [row["table_name"] for row in rows]
        missing = [t for t in EXPECTED_TABLES if t not in found]
        has_vector = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
        )
        if missing:
            raise RuntimeError(f"Schema init incomplete; missing tables: {missing}")
        print(
            f"Schema initialized successfully. pgvector={bool(has_vector)}, "
            f"tables={len(found)}/{len(EXPECTED_TABLES)} ({', '.join(found)})"
        )
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(init_db())


if __name__ == "__main__":
    main()
