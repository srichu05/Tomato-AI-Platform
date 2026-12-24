"""Async Valkey / Redis pooled client helper with TLS (rediss://) support."""

from typing import Any, Dict, Optional

import redis.asyncio as aioredis

from packages.shared.config import get_settings

_pool: Optional[aioredis.ConnectionPool] = None
_client: Optional[aioredis.Redis] = None


def _build_tls_kwargs(redis_url: str, cert_reqs: str, ca_cert_path: Optional[str]) -> Dict[str, Any]:
    if not redis_url.lower().startswith("rediss://"):
        return {}
    kwargs: Dict[str, Any] = {
        "ssl_cert_reqs": (cert_reqs or "required").lower(),
    }
    if ca_cert_path:
        kwargs["ssl_ca_certs"] = ca_cert_path
    return kwargs


async def init_redis() -> aioredis.Redis:
    """Initialize global async Redis/Valkey pool and client."""
    global _pool, _client
    if _client is not None:
        return _client

    settings = get_settings()
    if not settings.redis_url:
        raise RuntimeError("REDIS_URL is not configured.")

    tls_kwargs = _build_tls_kwargs(
        settings.redis_url,
        settings.redis_ssl_cert_reqs,
        settings.redis_ca_cert_path,
    )
    _pool = aioredis.ConnectionPool.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_timeout=5.0,
        socket_connect_timeout=5.0,
        health_check_interval=30,
        max_connections=50,
        **tls_kwargs,
    )
    _client = aioredis.Redis(connection_pool=_pool)
    return _client


async def close_redis() -> None:
    """Close Redis/Valkey client and pool cleanly on shutdown."""
    global _pool, _client
    if _client is not None:
        await _client.aclose()
        _client = None
    if _pool is not None:
        await _pool.aclose()
        _pool = None


def get_redis() -> aioredis.Redis:
    if _client is None:
        raise RuntimeError("Redis client has not been initialized.")
    return _client


async def check_redis_health() -> bool:
    """Run async PING against Valkey / Redis."""
    client = get_redis()
    return bool(await client.ping())
