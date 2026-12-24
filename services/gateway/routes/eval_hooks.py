"""Automated evaluation hooks (mounted only when ENABLE_EVAL_HOOKS=true)."""

import json
import uuid
from typing import Optional

from fastapi import APIRouter, Body

from packages.shared.config import get_settings
from packages.shared.db import get_db_pool
from packages.shared.models import (
    CreateEvalTeamRequest,
    CreateEvalTeamResponse,
    ProvidersResponse,
    generate_api_key,
)

router = APIRouter(prefix="/api/eval", tags=["eval-hooks"])


@router.post("/team", response_model=CreateEvalTeamResponse)
async def create_eval_team(
    body: Optional[CreateEvalTeamRequest] = Body(default=None),
) -> CreateEvalTeamResponse:
    """Create a team + API key in Postgres and return the raw key once."""
    req = body or CreateEvalTeamRequest()
    rpm_limit = req.rpm if req.rpm is not None else 60
    budget_inr = req.budget_inr if req.budget_inr is not None else 100.0
    blocked_topics = req.blocked_topics or []
    routing_policy = req.routing_policy or "cheapest"
    team_name = req.name or f"eval-team-{uuid.uuid4().hex[:8]}"

    raw_key, key_prefix, key_hash = generate_api_key(prefix="tm_")

    pool = get_db_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            team_id = await conn.fetchval(
                """
                INSERT INTO teams (name, routing_policy, budget_inr, blocked_topics)
                VALUES ($1, $2, $3, $4::jsonb)
                RETURNING id
                """,
                team_name,
                routing_policy,
                budget_inr,
                json.dumps(blocked_topics),
            )
            await conn.execute(
                """
                INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm_limit, is_active)
                VALUES ($1, $2, $3, $4, true)
                """,
                team_id,
                key_hash,
                key_prefix,
                rpm_limit,
            )

    return CreateEvalTeamResponse(api_key=raw_key)


@router.get("/providers", response_model=ProvidersResponse)
async def list_eval_providers() -> ProvidersResponse:
    """Return active, configured provider names accepted by X-Tomato-Chaos."""
    settings = get_settings()
    return ProvidersResponse(providers=settings.active_providers())
