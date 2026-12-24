"""M8 Mock Orders and Refund-Resolution Reference Agent API endpoints."""

import json
import logging
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apps.refund_agent.agent import DEFAULT_SYSTEM_PROMPT, REFUND_POLICY_DAYS, run_refund_agent
from packages.shared.config import get_settings
from packages.shared.db import get_db_pool
from packages.shared.models import generate_api_key, hash_api_key
from services.gateway.routes.prompts import fetch_active_prompt

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["refund-agent"])


class RefundAgentRequest(BaseModel):
    message: str = Field(..., min_length=1)
    order_id: Optional[str] = None
    model: str = "auto"


async def _get_or_create_agent_api_key(request: Request) -> tuple:
    """Resolve dedicated Refund Agent API key without hardcoding secrets in git."""
    settings = get_settings()
    if settings.refund_agent_api_key.strip():
        raw = settings.refund_agent_api_key.strip()
        return raw, hash_api_key(raw)

    cached = getattr(request.app.state, "refund_agent_runtime_key", None)
    if cached:
        return cached

    pool = get_db_pool()
    raw_key, key_prefix, key_hash = generate_api_key(prefix="tm_")
    async with pool.acquire() as conn:
        async with conn.transaction():
            team_id = await conn.fetchval(
                "SELECT id FROM teams WHERE name = 'Refund Agent' LIMIT 1"
            )
            if team_id is None:
                team_id = await conn.fetchval(
                    """
                    INSERT INTO teams (name, routing_policy, budget_inr, token_budget, blocked_topics)
                    VALUES ('Refund Agent', 'fastest', 250.0, 2000000, '[]'::jsonb)
                    RETURNING id
                    """
                )
            await conn.execute(
                """
                INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm_limit, is_active)
                VALUES ($1, $2, $3, 60, true)
                """,
                team_id,
                key_hash,
                key_prefix,
            )

    pair = (raw_key, key_hash)
    request.app.state.refund_agent_runtime_key = pair
    return pair


@router.get("/orders")
async def list_mock_orders() -> JSONResponse:
    """Return mock_orders so reviewers and Admin UI can watch refunds update live."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT order_id, customer_name, status, total_inr, delivered_at, items, refund_status
            FROM mock_orders
            ORDER BY order_id ASC
            """
        )
    orders: List[Dict[str, Any]] = []
    for r in rows:
        items = r["items"]
        if isinstance(items, str):
            items = json.loads(items)
        orders.append(
            {
                "order_id": r["order_id"],
                "customer_name": r["customer_name"],
                "status": r["status"],
                "total_inr": float(r["total_inr"]),
                "delivered_at": r["delivered_at"].isoformat() if r["delivered_at"] else None,
                "items": items if isinstance(items, list) else [],
                "refund_status": r["refund_status"],
            }
        )
    return JSONResponse(status_code=200, content={"orders": orders})


@router.post("/agent/refund")
async def invoke_refund_agent(body: RefundAgentRequest, request: Request) -> JSONResponse:
    """Run Tomato refund agent strictly through POST /v1/chat/completions."""
    settings = get_settings()
    pool = get_db_pool()
    api_key, key_hash = await _get_or_create_agent_api_key(request)

    # Pull active promoted prompt if available
    system_prompt = DEFAULT_SYSTEM_PROMPT
    try:
        active = await fetch_active_prompt("tomato_refund_policy")
        if active and active.get("template"):
            tpl = str(active["template"])
            tpl = tpl.replace("{{policy_days}}", str(REFUND_POLICY_DAYS))
            if body.order_id:
                tpl = tpl.replace("{{order_id}}", body.order_id.strip().upper())
            tpl = tpl.replace("{{customer_name}}", "the customer")
            system_prompt = (
                f"{tpl}\n\n"
                "Always call get_order and check_refund_eligibility before promising or issuing a refund. "
                "Only call issue_refund if eligible."
            )
    except Exception as exc:
        logger.warning("Could not load promoted prompt (%s); using default.", type(exc).__name__)

    if settings.gateway_public_url.strip():
        gateway_base = f"{settings.gateway_public_url.rstrip('/')}/v1"
        result = await run_refund_agent(
            message=body.message,
            order_id=body.order_id,
            api_key=api_key,
            http_client=request.app.state.http_client,
            db_pool=pool,
            gateway_base_url=gateway_base,
            model=body.model,
            system_prompt=system_prompt,
        )
    else:
        # In-process ASGI call traverses the FULL POST /v1/chat/completions pipeline
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=request.app),
            base_url="http://gateway.internal",
            timeout=30.0,
        ) as local_client:
            result = await run_refund_agent(
                message=body.message,
                order_id=body.order_id,
                api_key=api_key,
                http_client=local_client,
                db_pool=pool,
                gateway_base_url="http://gateway.internal/v1",
                model=body.model,
                system_prompt=system_prompt,
            )

    # Fetch recent persisted traces for this agent key (if worker already flushed them)
    gateway_traces: List[Dict[str, Any]] = []
    try:
        async with pool.acquire() as conn:
            key_id = await conn.fetchval(
                "SELECT id::text FROM api_keys WHERE key_hash = $1",
                key_hash,
            )
            if key_id:
                rows = await conn.fetch(
                    """
                    SELECT id::text, provider, model_used, total_tokens, cost_inr, latency_ms, status_code, created_at
                    FROM traces
                    WHERE api_key_id = $1::uuid
                    ORDER BY created_at DESC
                    LIMIT 10
                    """,
                    key_id,
                )
                gateway_traces = [
                    {
                        "id": r["id"],
                        "provider": r["provider"],
                        "model_used": r["model_used"],
                        "total_tokens": int(r["total_tokens"] or 0),
                        "cost_inr": round(float(r["cost_inr"] or 0), 6),
                        "latency_ms": int(r["latency_ms"] or 0),
                        "status_code": r["status_code"],
                        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                    }
                    for r in rows
                ]
    except Exception as exc:
        logger.warning("Failed fetching agent traces: %s", type(exc).__name__)

    return JSONResponse(status_code=200, content={**result, "gateway_traces": gateway_traces})
