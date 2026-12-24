"""Async PostgreSQL connection pool helper (asyncpg + Neon TLS support)."""

import ssl
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

from packages.shared.config import get_settings

_pool: Optional[asyncpg.Pool] = None


def parse_asyncpg_dsn(raw_dsn: str) -> Tuple[str, Dict[str, Any]]:
    """Normalize DATABASE_URL for raw asyncpg compatibility.

    - Converts postgresql+asyncpg:// -> postgresql:// defensively.
    - Maps ?sslmode=... to asyncpg's `ssl` keyword argument.
    - Strips Neon-specific `channel_binding` query param if present.
    """
    dsn = raw_dsn.strip()
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn[len("postgresql+asyncpg://") :]

    parts = urlsplit(dsn)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))

    connect_kwargs: Dict[str, Any] = {}
    sslmode = params.pop("sslmode", None)
    params.pop("channel_binding", None)

    if sslmode:
        mode = sslmode.lower()
        if mode in ("require", "prefer", "allow"):
            connect_kwargs["ssl"] = "require"
        elif mode in ("verify-ca", "verify-full"):
            connect_kwargs["ssl"] = ssl.create_default_context()
        elif mode == "disable":
            connect_kwargs["ssl"] = False

    clean_query = urlencode(params)
    clean_dsn = urlunsplit((parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment))
    return clean_dsn, connect_kwargs


async def init_db_pool() -> asyncpg.Pool:
    """Initialize global asyncpg pool during FastAPI lifespan startup."""
    global _pool
    if _pool is not None:
        return _pool

    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")

    dsn, connect_kwargs = parse_asyncpg_dsn(settings.database_url)
    _pool = await asyncpg.create_pool(
        dsn=dsn,
        min_size=1,
        max_size=10,
        command_timeout=10,
        timeout=15,
        **connect_kwargs,
    )
    return _pool


async def close_db_pool() -> None:
    """Close global asyncpg pool cleanly on shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_db_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool has not been initialized.")
    return _pool


async def check_db_health() -> bool:
    """Run lightweight SELECT 1 health check against Postgres."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        result = await conn.fetchval("SELECT 1")
    return result == 1
