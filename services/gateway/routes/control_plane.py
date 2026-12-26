"""G1 Control Plane CRUD API for teams and API keys with immediate Valkey invalidation."""

import hmac
import json
import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from packages.shared.config import get_settings
from packages.shared.db import get_db_pool
from packages.shared.models import generate_api_key
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["control-plane"])

_VALID_POLICIES = {"cheapest", "fastest", "best_quality"}


class CreateTeamRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    routing_policy: str = "cheapest"
    budget_inr: float = Field(default=100.0, ge=0.0)
    token_budget: int = Field(default=1_000_000, ge=0)
    blocked_topics: List[str] = Field(default_factory=list)
    rpm_limit: int = Field(default=60, ge=1)


class UpdateTeamRequest(BaseModel):
    routing_policy: Optional[str] = None
    budget_inr: Optional[float] = Field(default=None, ge=0.0)
    token_budget: Optional[int] = Field(default=None, ge=0)
    blocked_topics: Optional[List[str]] = None


class CreateKeyRequest(BaseModel):
    rpm_limit: int = Field(default=60, ge=1)


def require_admin_key(
    x_admin_key: Optional[str] = Header(default=None, alias="X-Admin-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> None:
    """Validate X-Admin-Key or Bearer <ADMIN_API_KEY> using constant-time compare."""
    expected = get_settings().admin_api_key
    supplied: Optional[str] = None
    if x_admin_key:
        supplied = x_admin_key.strip()
    elif authorization and authorization.strip().lower().startswith("bearer "):
        supplied = authorization.strip().split(" ", 1)[1].strip()

    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=401,
            detail={"error": {"message": "Invalid or missing admin API key.", "type": "authentication_error"}},
        )


def _validate_policy(policy: str) -> str:
    cleaned = policy.strip().lower()
    if cleaned not in _VALID_POLICIES:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "message": f"Invalid routing_policy '{policy}'. Must be one of: {sorted(_VALID_POLICIES)}.",
                    "type": "invalid_request_error",
                }
            },
        )
    return cleaned


async def _invalidate_key_hashes(key_hashes: List[str]) -> None:
    if not key_hashes:
        return
    try:
        r = get_redis()
        cache_keys = [f"apikey:{h}" for h in key_hashes if h]
        if cache_keys:
            await r.delete(*cache_keys)
    except Exception as exc:
        logger.warning("Failed to invalidate Valkey API key cache: %s", type(exc).__name__)


@router.get("/teams")
async def list_teams() -> JSONResponse:
    """Read-only list of teams with active key counts, policy, budgets, and spend."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                t.id::text AS id,
                t.name,
                t.routing_policy,
                t.budget_inr,
                t.token_budget,
                t.blocked_topics,
                t.created_at,
                COALESCE(k.active_keys, 0)::int AS active_keys,
                COALESCE(tr.spend_inr, 0) AS spend_inr,
                COALESCE(tr.total_tokens, 0)::bigint AS total_tokens
            FROM teams t
            LEFT JOIN (
                SELECT team_id, COUNT(*) AS active_keys
                FROM api_keys
                WHERE is_active = true
                GROUP BY team_id
            ) k ON k.team_id = t.id
            LEFT JOIN (
                SELECT team_id, SUM(cost_inr) AS spend_inr, SUM(total_tokens) AS total_tokens
                FROM traces
                WHERE is_shadow = false
                GROUP BY team_id
            ) tr ON tr.team_id = t.id
            ORDER BY t.created_at DESC
            """
        )

    teams: List[Dict[str, Any]] = []
    for row in rows:
        topics = row["blocked_topics"]
        if isinstance(topics, str):
            topics = json.loads(topics)
        budget = float(row["budget_inr"] or 0)
        spend = float(row["spend_inr"] or 0)
        teams.append(
            {
                "id": row["id"],
                "name": row["name"],
                "routing_policy": row["routing_policy"],
                "budget_inr": round(budget, 4),
                "token_budget": int(row["token_budget"] or 0),
                "blocked_topics": topics if isinstance(topics, list) else [],
                "active_keys": int(row["active_keys"] or 0),
                "spend_inr": round(spend, 6),
                "remaining_budget_inr": round(max(0.0, budget - spend), 6),
                "total_tokens": int(row["total_tokens"] or 0),
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            }
        )
    return JSONResponse(status_code=200, content={"teams": teams})


@router.post("/teams", dependencies=[Depends(require_admin_key)])
async def create_team(body: CreateTeamRequest) -> JSONResponse:
    """Create a team + initial tm_... API key (raw key returned once)."""
    policy = _validate_policy(body.routing_policy)
    raw_key, key_prefix, key_hash = generate_api_key(prefix="tm_")

    pool = get_db_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            team_id = await conn.fetchval(
                """
                INSERT INTO teams (name, routing_policy, budget_inr, token_budget, blocked_topics)
                VALUES ($1, $2, $3, $4, $5::jsonb)
                RETURNING id::text
                """,
                body.name.strip(),
                policy,
                body.budget_inr,
                body.token_budget,
                json.dumps(body.blocked_topics),
            )
            key_id = await conn.fetchval(
                """
                INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm_limit, is_active)
                VALUES ($1::uuid, $2, $3, $4, true)
                RETURNING id::text
                """,
                team_id,
                key_hash,
                key_prefix,
                body.rpm_limit,
            )

    return JSONResponse(
        status_code=201,
        content={
            "id": team_id,
            "name": body.name.strip(),
            "routing_policy": policy,
            "budget_inr": body.budget_inr,
            "token_budget": body.token_budget,
            "blocked_topics": body.blocked_topics,
            "key_id": key_id,
            "key_prefix": key_prefix,
            "api_key": raw_key,
        },
    )


@router.patch("/teams/{team_id}", dependencies=[Depends(require_admin_key)])
async def update_team(team_id: str, body: UpdateTeamRequest) -> JSONResponse:
    """Update team policy/budgets/blocked_topics and invalidate cached API keys immediately."""
    updates: List[str] = []
    params: List[Any] = []

    if body.routing_policy is not None:
        policy = _validate_policy(body.routing_policy)
        params.append(policy)
        updates.append(f"routing_policy = ${len(params)}")
    if body.budget_inr is not None:
        params.append(body.budget_inr)
        updates.append(f"budget_inr = ${len(params)}")
    if body.token_budget is not None:
        params.append(body.token_budget)
        updates.append(f"token_budget = ${len(params)}")
    if body.blocked_topics is not None:
        params.append(json.dumps(body.blocked_topics))
        updates.append(f"blocked_topics = ${len(params)}::jsonb")

    if not updates:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": "No update fields provided.", "type": "invalid_request_error"}},
        )

    params.append(team_id)
    id_idx = len(params)

    pool = get_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            UPDATE teams
            SET {", ".join(updates)}
            WHERE id = ${id_idx}::uuid
            RETURNING id::text, name, routing_policy, budget_inr, token_budget, blocked_topics
            """,
            *params,
        )
        if row is None:
            raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})

        key_rows = await conn.fetch(
            "SELECT key_hash FROM api_keys WHERE team_id = $1::uuid",
            team_id,
        )

    await _invalidate_key_hashes([r["key_hash"] for r in key_rows])

    topics = row["blocked_topics"]
    if isinstance(topics, str):
        topics = json.loads(topics)
    return JSONResponse(
        status_code=200,
        content={
            "id": row["id"],
            "name": row["name"],
            "routing_policy": row["routing_policy"],
            "budget_inr": float(row["budget_inr"]),
            "token_budget": int(row["token_budget"]),
            "blocked_topics": topics if isinstance(topics, list) else [],
            "invalidated_keys": len(key_rows),
        },
    )


@router.get("/teams/{team_id}/keys")
async def list_team_keys(team_id: str) -> JSONResponse:
    """Read-only list of safe API key metadata for a team (never returns hashes or raw keys)."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM teams WHERE id = $1::uuid", team_id)
        if not exists:
            raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})
        rows = await conn.fetch(
            """
            SELECT id::text, key_prefix, rpm_limit, is_active, created_at
            FROM api_keys
            WHERE team_id = $1::uuid
            ORDER BY created_at DESC
            """,
            team_id,
        )
    keys = [
        {
            "id": r["id"],
            "key_prefix": r["key_prefix"],
            "rpm_limit": int(r["rpm_limit"] or 60),
            "is_active": bool(r["is_active"]),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return JSONResponse(status_code=200, content={"team_id": team_id, "keys": keys})


@router.post("/teams/{team_id}/keys", dependencies=[Depends(require_admin_key)])
async def create_team_key(team_id: str, body: CreateKeyRequest) -> JSONResponse:
    """Generate an additional API key for a team with a custom RPM limit."""
    raw_key, key_prefix, key_hash = generate_api_key(prefix="tm_")
    pool = get_db_pool()
    async with pool.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM teams WHERE id = $1::uuid", team_id)
        if not exists:
            raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})
        key_id = await conn.fetchval(
            """
            INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm_limit, is_active)
            VALUES ($1::uuid, $2, $3, $4, true)
            RETURNING id::text
            """,
            team_id,
            key_hash,
            key_prefix,
            body.rpm_limit,
        )

    return JSONResponse(
        status_code=201,
        content={
            "id": key_id,
            "team_id": team_id,
            "key_prefix": key_prefix,
            "rpm_limit": body.rpm_limit,
            "api_key": raw_key,
        },
    )


@router.delete("/keys/{key_id}", dependencies=[Depends(require_admin_key)])
async def revoke_api_key(key_id: str) -> JSONResponse:
    """Revoke an API key immediately and purge it from Valkey cache."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        key_hash = await conn.fetchval(
            """
            UPDATE api_keys
            SET is_active = false
            WHERE id = $1::uuid
            RETURNING key_hash
            """,
            key_id,
        )
    if key_hash is None:
        raise HTTPException(status_code=404, detail={"error": {"message": "API key not found."}})

    await _invalidate_key_hashes([str(key_hash)])
    return JSONResponse(status_code=200, content={"id": key_id, "revoked": True})


@router.delete("/teams/{team_id}", dependencies=[Depends(require_admin_key)])
async def delete_team(team_id: str) -> JSONResponse:
    """Delete a team, its traces, cascaded API keys/cache rows, and purge Valkey cache."""
    try:
        parsed_id = str(UUID(team_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": "Invalid team_id UUID.", "type": "invalid_request_error"}},
        ) from exc

    pool = get_db_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            exists = await conn.fetchval("SELECT 1 FROM teams WHERE id = $1::uuid", parsed_id)
            if not exists:
                raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})

            key_rows = await conn.fetch(
                "SELECT key_hash FROM api_keys WHERE team_id = $1::uuid",
                parsed_id,
            )
            deleted_traces = await conn.execute(
                "DELETE FROM traces WHERE team_id = $1::uuid",
                parsed_id,
            )
            await conn.execute(
                "DELETE FROM teams WHERE id = $1::uuid",
                parsed_id,
            )

    await _invalidate_key_hashes([str(r["key_hash"]) for r in key_rows])
    trace_count = 0
    if isinstance(deleted_traces, str) and deleted_traces.startswith("DELETE "):
        try:
            trace_count = int(deleted_traces.split(" ", 1)[1])
        except ValueError:
            trace_count = 0

    return JSONResponse(
        status_code=200,
        content={
            "id": parsed_id,
            "deleted": True,
            "invalidated_keys": len(key_rows),
            "deleted_traces": trace_count,
        },
    )
