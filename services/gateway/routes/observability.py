"""M7 Observability & G3 Shadow Comparison read-only API endpoints."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from packages.shared.db import get_db_pool
from services.gateway.semantic_cache import get_cache_stats

router = APIRouter(prefix="/api", tags=["observability"])


def _safe_float(value: Any, decimals: int = 4) -> float:
    if value is None:
        return 0.0
    return round(float(value), decimals)


@router.get("/metrics/overview")
async def metrics_overview(
    team_id: Optional[str] = Query(default=None),
    hours: int = Query(default=24, ge=1, le=720),
) -> JSONResponse:
    """Aggregate gateway KPIs excluding shadow traffic."""
    pool = get_db_pool()
    conditions = ["is_shadow = false", "created_at >= NOW() - make_interval(hours => $1)"]
    params: List[Any] = [hours]
    if team_id:
        params.append(team_id)
        conditions.append(f"team_id = ${len(params)}::uuid")

    where_sql = " AND ".join(conditions)
    query = f"""
        SELECT
            COUNT(*)::int AS total_requests,
            COUNT(*) FILTER (WHERE status_code >= 400)::int AS error_count,
            COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY latency_ms), 0) AS p50_latency_ms,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
            COALESCE(SUM(cost_inr), 0) AS total_cost_inr,
            COALESCE(SUM(total_tokens), 0)::bigint AS total_tokens,
            COUNT(*) FILTER (WHERE cache_hit = true)::int AS cache_hits,
            COUNT(*) FILTER (WHERE fallback_used = true)::int AS fallback_count,
            COUNT(*) FILTER (WHERE pii_redacted = true)::int AS pii_redacted_count
        FROM traces
        WHERE {where_sql}
    """

    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, *params)

    total = int(row["total_requests"] or 0) if row else 0
    errors = int(row["error_count"] or 0) if row else 0
    cache_hits = int(row["cache_hits"] or 0) if row else 0
    fallbacks = int(row["fallback_count"] or 0) if row else 0

    return JSONResponse(
        status_code=200,
        content={
            "window_hours": hours,
            "team_id": team_id,
            "total_requests": total,
            "error_count": errors,
            "error_rate": round(errors / total, 4) if total > 0 else 0.0,
            "p50_latency_ms": _safe_float(row["p50_latency_ms"], 2) if row else 0.0,
            "p95_latency_ms": _safe_float(row["p95_latency_ms"], 2) if row else 0.0,
            "total_cost_inr": _safe_float(row["total_cost_inr"], 6) if row else 0.0,
            "total_tokens": int(row["total_tokens"] or 0) if row else 0,
            "cache_hit_rate": round(cache_hits / total, 4) if total > 0 else 0.0,
            "fallback_rate": round(fallbacks / total, 4) if total > 0 else 0.0,
            "pii_redacted_count": int(row["pii_redacted_count"] or 0) if row else 0,
        },
    )


@router.get("/metrics/teams")
async def metrics_teams(
    hours: int = Query(default=24, ge=1, le=720),
) -> JSONResponse:
    """Per-team latency, error rate, cache hits, tokens, spend, and remaining budget."""
    pool = get_db_pool()
    query = """
        SELECT
            t.id::text AS team_id,
            t.name AS team_name,
            t.routing_policy,
            t.budget_inr,
            COUNT(tr.id)::int AS requests,
            COUNT(tr.id) FILTER (WHERE tr.status_code >= 400)::int AS error_count,
            COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY tr.latency_ms), 0) AS p50_latency_ms,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY tr.latency_ms), 0) AS p95_latency_ms,
            COUNT(tr.id) FILTER (WHERE tr.cache_hit = true)::int AS cache_hits,
            COALESCE(SUM(tr.total_tokens), 0)::bigint AS total_tokens,
            COALESCE(SUM(tr.cost_inr), 0) AS spend_inr
        FROM teams t
        LEFT JOIN traces tr
            ON tr.team_id = t.id
           AND tr.is_shadow = false
           AND tr.created_at >= NOW() - make_interval(hours => $1)
        GROUP BY t.id, t.name, t.routing_policy, t.budget_inr
        ORDER BY spend_inr DESC, t.name ASC
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(query, hours)

    teams: List[Dict[str, Any]] = []
    for row in rows:
        req = int(row["requests"] or 0)
        err = int(row["error_count"] or 0)
        budget = _safe_float(row["budget_inr"], 4)
        spend = _safe_float(row["spend_inr"], 6)
        teams.append(
            {
                "team_id": row["team_id"],
                "team_name": row["team_name"],
                "routing_policy": row["routing_policy"],
                "requests": req,
                "error_rate": round(err / req, 4) if req > 0 else 0.0,
                "p50_latency_ms": _safe_float(row["p50_latency_ms"], 2),
                "p95_latency_ms": _safe_float(row["p95_latency_ms"], 2),
                "cache_hits": int(row["cache_hits"] or 0),
                "total_tokens": int(row["total_tokens"] or 0),
                "spend_inr": spend,
                "budget_inr": budget,
                "remaining_budget_inr": round(max(0.0, budget - spend), 6),
            }
        )

    return JSONResponse(status_code=200, content={"window_hours": hours, "teams": teams})


@router.get("/traces")
async def list_traces(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    team_id: Optional[str] = Query(default=None),
    provider: Optional[str] = Query(default=None),
    is_shadow: Optional[bool] = Query(default=None),
    cache_hit: Optional[bool] = Query(default=None),
    status_code: Optional[int] = Query(default=None),
) -> JSONResponse:
    """Paginated recent request traces with optional filters."""
    pool = get_db_pool()
    conditions: List[str] = []
    params: List[Any] = []

    if team_id is not None:
        params.append(team_id)
        conditions.append(f"team_id = ${len(params)}::uuid")
    if provider is not None:
        params.append(provider.strip().lower())
        conditions.append(f"LOWER(provider) = ${len(params)}")
    if is_shadow is not None:
        params.append(is_shadow)
        conditions.append(f"is_shadow = ${len(params)}")
    if cache_hit is not None:
        params.append(cache_hit)
        conditions.append(f"cache_hit = ${len(params)}")
    if status_code is not None:
        params.append(status_code)
        conditions.append(f"status_code = ${len(params)}")

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.extend([limit, offset])
    limit_idx = len(params) - 1
    offset_idx = len(params)

    query = f"""
        SELECT
            id::text,
            team_id::text,
            api_key_id::text,
            route,
            model_requested,
            model_used,
            provider,
            prompt_tokens,
            completion_tokens,
            total_tokens,
            cost_inr,
            latency_ms,
            ttft_ms,
            status_code,
            error_type,
            cache_hit,
            fallback_used,
            pii_redacted,
            is_shadow,
            created_at
        FROM traces
        {where_sql}
        ORDER BY created_at DESC
        LIMIT ${limit_idx} OFFSET ${offset_idx}
    """

    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(query, *params)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": f"Invalid trace query filter: {type(exc).__name__}"}},
        ) from exc

    traces = [
        {
            "id": r["id"],
            "team_id": r["team_id"],
            "api_key_id": r["api_key_id"],
            "route": r["route"],
            "model_requested": r["model_requested"],
            "model_used": r["model_used"],
            "provider": r["provider"],
            "prompt_tokens": int(r["prompt_tokens"] or 0),
            "completion_tokens": int(r["completion_tokens"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "cost_inr": _safe_float(r["cost_inr"], 6),
            "latency_ms": int(r["latency_ms"] or 0),
            "ttft_ms": r["ttft_ms"],
            "status_code": r["status_code"],
            "error_type": r["error_type"],
            "cache_hit": bool(r["cache_hit"]),
            "fallback_used": bool(r["fallback_used"]),
            "pii_redacted": bool(r["pii_redacted"]),
            "is_shadow": bool(r["is_shadow"]),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return JSONResponse(status_code=200, content={"limit": limit, "offset": offset, "count": len(traces), "traces": traces})


@router.get("/cache/stats")
async def cache_stats(
    team_id: Optional[str] = Query(default=None),
) -> JSONResponse:
    """Global (and optional per-team) cache hit rate + active pgvector entry count."""
    stats = await get_cache_stats(team_id=team_id)
    return JSONResponse(status_code=200, content=stats)


@router.get("/shadow/report")
async def shadow_report(
    team_id: Optional[str] = Query(default=None),
    hours: int = Query(default=24, ge=1, le=720),
) -> JSONResponse:
    """Side-by-side comparison of primary vs shadow candidate traffic."""
    pool = get_db_pool()
    conditions = ["created_at >= NOW() - make_interval(hours => $1)"]
    params: List[Any] = [hours]
    if team_id:
        params.append(team_id)
        conditions.append(f"team_id = ${len(params)}::uuid")
    where_sql = " AND ".join(conditions)

    summary_sql = f"""
        SELECT
            is_shadow,
            COUNT(*)::int AS count,
            COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
            COALESCE(AVG(cost_inr), 0) AS avg_cost_inr,
            COALESCE(SUM(cost_inr), 0) AS total_cost_inr,
            COUNT(*) FILTER (WHERE status_code >= 400)::int AS error_count
        FROM traces
        WHERE {where_sql}
        GROUP BY is_shadow
    """
    by_model_sql = f"""
        SELECT
            is_shadow,
            provider,
            model_used,
            COUNT(*)::int AS count,
            COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
            COALESCE(AVG(cost_inr), 0) AS avg_cost_inr,
            COALESCE(SUM(cost_inr), 0) AS total_cost_inr,
            COUNT(*) FILTER (WHERE status_code >= 400)::int AS error_count
        FROM traces
        WHERE {where_sql}
        GROUP BY is_shadow, provider, model_used
        ORDER BY is_shadow ASC, count DESC
    """

    def _bucket(row: Optional[Any]) -> Dict[str, Any]:
        if row is None:
            return {
                "count": 0,
                "avg_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
                "avg_cost_inr": 0.0,
                "total_cost_inr": 0.0,
                "error_rate": 0.0,
            }
        cnt = int(row["count"] or 0)
        err = int(row["error_count"] or 0)
        return {
            "count": cnt,
            "avg_latency_ms": _safe_float(row["avg_latency_ms"], 2),
            "p95_latency_ms": _safe_float(row["p95_latency_ms"], 2),
            "avg_cost_inr": _safe_float(row["avg_cost_inr"], 6),
            "total_cost_inr": _safe_float(row["total_cost_inr"], 6),
            "error_rate": round(err / cnt, 4) if cnt > 0 else 0.0,
        }

    async with pool.acquire() as conn:
        summary_rows = await conn.fetch(summary_sql, *params)
        model_rows = await conn.fetch(by_model_sql, *params)

    summary_map = {bool(r["is_shadow"]): r for r in summary_rows}
    by_model = [
        {
            "is_shadow": bool(r["is_shadow"]),
            "provider": r["provider"],
            "model_used": r["model_used"],
            **_bucket(r),
        }
        for r in model_rows
    ]

    return JSONResponse(
        status_code=200,
        content={
            "window_hours": hours,
            "team_id": team_id,
            "primary": _bucket(summary_map.get(False)),
            "shadow": _bucket(summary_map.get(True)),
            "by_model": by_model,
        },
    )
