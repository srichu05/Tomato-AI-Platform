"""Bonus MCP Server exposing Tomato AI Platform observability & budget tools."""

from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from packages.shared.config import get_settings
from packages.shared.db import get_db_pool, init_db_pool
from packages.shared.redis_client import get_redis, init_redis
from services.gateway.circuit_breaker import CircuitBreaker

mcp = FastMCP("tomato-ai-platform")


async def _ensure_pool(db_pool: Optional[Any]) -> Any:
    if db_pool is not None:
        return db_pool
    try:
        return get_db_pool()
    except RuntimeError:
        return await init_db_pool()


async def _ensure_redis(redis_client: Optional[Any]) -> Any:
    if redis_client is not None:
        return redis_client
    try:
        return get_redis()
    except RuntimeError:
        return await init_redis()


async def _query_top_spending_team(
    hours: int = 24,
    db_pool: Optional[Any] = None,
) -> Dict[str, Any]:
    pool = await _ensure_pool(db_pool)
    safe_hours = max(1, min(720, int(hours)))
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                t.id::text AS team_id,
                t.name AS team_name,
                COUNT(tr.id)::int AS requests,
                COALESCE(SUM(tr.total_tokens), 0)::bigint AS total_tokens,
                COALESCE(SUM(tr.cost_inr), 0) AS spend_inr
            FROM teams t
            LEFT JOIN traces tr
                ON tr.team_id = t.id
               AND tr.is_shadow = false
               AND tr.created_at >= NOW() - make_interval(hours => $1)
            GROUP BY t.id, t.name
            ORDER BY spend_inr DESC, requests DESC
            LIMIT 10
            """,
            safe_hours,
        )
    leaderboard = [
        {
            "team_id": r["team_id"],
            "team_name": r["team_name"],
            "requests": int(r["requests"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "spend_inr": round(float(r["spend_inr"] or 0), 6),
        }
        for r in rows
    ]
    return {
        "window_hours": safe_hours,
        "top_team": leaderboard[0] if leaderboard else None,
        "leaderboard": leaderboard,
    }


async def _query_provider_error_rates(
    hours: int = 24,
    db_pool: Optional[Any] = None,
) -> Dict[str, Any]:
    pool = await _ensure_pool(db_pool)
    safe_hours = max(1, min(720, int(hours)))
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                COALESCE(NULLIF(provider, ''), 'unknown') AS provider,
                COUNT(*)::int AS requests,
                COUNT(*) FILTER (WHERE status_code >= 400)::int AS error_count,
                COUNT(*) FILTER (WHERE fallback_used = true)::int AS fallback_count,
                COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY latency_ms), 0) AS p50_latency_ms,
                COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms
            FROM traces
            WHERE is_shadow = false
              AND created_at >= NOW() - make_interval(hours => $1)
            GROUP BY 1
            ORDER BY requests DESC
            """,
            safe_hours,
        )
    providers = []
    for r in rows:
        req = int(r["requests"] or 0)
        err = int(r["error_count"] or 0)
        providers.append(
            {
                "provider": r["provider"],
                "requests": req,
                "error_count": err,
                "error_rate": round(err / req, 4) if req > 0 else 0.0,
                "fallback_count": int(r["fallback_count"] or 0),
                "p50_latency_ms": round(float(r["p50_latency_ms"] or 0), 2),
                "p95_latency_ms": round(float(r["p95_latency_ms"] or 0), 2),
            }
        )
    return {"window_hours": safe_hours, "providers": providers}


async def _query_circuit_breaker_status(
    redis_client: Optional[Any] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    r = await _ensure_redis(redis_client)
    cb = CircuitBreaker(settings, redis_client=r)
    status = await cb.get_status(settings.active_providers())
    return {"providers": status}


async def _query_recent_traces(
    limit: int = 10,
    team_id: Optional[str] = None,
    db_pool: Optional[Any] = None,
) -> Dict[str, Any]:
    pool = await _ensure_pool(db_pool)
    safe_limit = max(1, min(100, int(limit)))
    params: List[Any] = []
    where_sql = ""
    if team_id:
        params.append(team_id)
        where_sql = "WHERE team_id = $1::uuid"
    params.append(safe_limit)
    limit_idx = len(params)

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT
                id::text, team_id::text, route, provider, model_used,
                total_tokens, cost_inr, latency_ms, status_code,
                cache_hit, fallback_used, pii_redacted, is_shadow, created_at
            FROM traces
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ${limit_idx}
            """,
            *params,
        )
    traces = [
        {
            "id": r["id"],
            "team_id": r["team_id"],
            "route": r["route"],
            "provider": r["provider"],
            "model_used": r["model_used"],
            "total_tokens": int(r["total_tokens"] or 0),
            "cost_inr": round(float(r["cost_inr"] or 0), 6),
            "latency_ms": int(r["latency_ms"] or 0),
            "status_code": r["status_code"],
            "cache_hit": bool(r["cache_hit"]),
            "fallback_used": bool(r["fallback_used"]),
            "pii_redacted": bool(r["pii_redacted"]),
            "is_shadow": bool(r["is_shadow"]),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return {"count": len(traces), "traces": traces}


@mcp.tool()
async def get_top_spending_team(hours: int = 24) -> Dict[str, Any]:
    """Return the team spend leaderboard over the last `hours` (e.g. 'which team spent the most yesterday?')."""
    return await _query_top_spending_team(hours=hours)


@mcp.tool()
async def get_provider_error_rates(hours: int = 24) -> Dict[str, Any]:
    """Return error rate, p50/p95 latency, and fallback count per LLM provider."""
    return await _query_provider_error_rates(hours=hours)


@mcp.tool()
async def get_circuit_breaker_status() -> Dict[str, Any]:
    """Return live Valkey circuit breaker states for active providers."""
    return await _query_circuit_breaker_status()


@mcp.tool()
async def list_recent_traces(limit: int = 10, team_id: Optional[str] = None) -> Dict[str, Any]:
    """Return sanitized recent request traces (no raw prompts or PII)."""
    return await _query_recent_traces(limit=limit, team_id=team_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
