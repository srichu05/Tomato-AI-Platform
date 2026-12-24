"""API key authentication dependency using SHA-256 hash + Valkey cache."""

import json
import logging
from typing import Optional

from fastapi import Header, HTTPException

from packages.shared.db import get_db_pool
from packages.shared.models import AuthenticatedKey, hash_api_key
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 60


def _unauthorized(message: str = "Invalid or missing API key.") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"error": {"message": message, "type": "authentication_error"}},
    )


def _extract_bearer_token(authorization: Optional[str]) -> str:
    if not authorization:
        raise _unauthorized("Missing Authorization header.")
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise _unauthorized("Authorization header must use Bearer <api_key>.")
    return parts[1].strip()


async def get_authenticated_key(
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> AuthenticatedKey:
    """Authenticate Bearer token via Valkey cache first, then Postgres fallback."""
    raw_key = _extract_bearer_token(authorization)
    key_hash = hash_api_key(raw_key)
    cache_key = f"apikey:{key_hash}"

    # 1. Fast Valkey lookup
    redis_client = None
    try:
        redis_client = get_redis()
        cached = await redis_client.get(cache_key)
        if cached:
            return AuthenticatedKey.model_validate_json(cached)
    except Exception as exc:
        logger.warning("Valkey auth cache unavailable, falling back to Postgres: %s", type(exc).__name__)

    # 2. Postgres fallback
    pool = get_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                k.id::text AS api_key_id,
                t.id::text AS team_id,
                t.name AS team_name,
                t.routing_policy,
                k.rpm_limit,
                t.budget_inr,
                t.token_budget,
                t.blocked_topics
            FROM api_keys k
            JOIN teams t ON t.id = k.team_id
            WHERE k.key_hash = $1 AND k.is_active = true
            """,
            key_hash,
        )

    if row is None:
        raise _unauthorized("API key not found or inactive.")

    blocked_raw = row["blocked_topics"]
    if isinstance(blocked_raw, str):
        blocked_topics = json.loads(blocked_raw)
    elif isinstance(blocked_raw, list):
        blocked_topics = [str(item) for item in blocked_raw]
    else:
        blocked_topics = []

    auth_ctx = AuthenticatedKey(
        api_key_id=row["api_key_id"],
        team_id=row["team_id"],
        team_name=row["team_name"],
        routing_policy=row["routing_policy"] or "cheapest",
        rpm_limit=int(row["rpm_limit"] or 60),
        budget_inr=row["budget_inr"],
        token_budget=int(row["token_budget"] or 1_000_000),
        blocked_topics=blocked_topics,
    )

    # 3. Populate Valkey cache (best-effort)
    if redis_client is not None:
        try:
            await redis_client.set(cache_key, auth_ctx.model_dump_json(), ex=_CACHE_TTL_SECONDS)
        except Exception as exc:
            logger.warning("Failed to cache API key in Valkey: %s", type(exc).__name__)

    return auth_ctx
