"""Per-key RPM rate limits, per-team INR/token budgets, and usage accounting (M3)."""

from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any, AsyncIterator, Callable, Coroutine, Dict, Optional, Tuple

from fastapi import HTTPException

from packages.shared.db import get_db_pool
from packages.shared.pricing import calculate_cost_inr
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)

_BUDGET_CACHE_TTL_SECONDS = 86400  # 24h so Phase 2 accounting persists before Phase 3 trace writes
_RPM_WINDOW_TTL_SECONDS = 90


def _rpm_key(api_key_id: str, now_utc: datetime) -> str:
    return f"rpm:{api_key_id}:{now_utc.strftime('%Y%m%d%H%M')}"


def _budget_inr_key(team_id: str) -> str:
    return f"budget:inr:{team_id}"


def _budget_tokens_key(team_id: str) -> str:
    return f"budget:tokens:{team_id}"


async def check_rpm_limit(api_key_id: str, rpm_limit: int, redis_client: Optional[Any] = None) -> None:
    """Enforce per-key fixed-window minute RPM limit atomically in Valkey."""
    if rpm_limit <= 0:
        return

    now = datetime.now(timezone.utc)
    key = _rpm_key(api_key_id, now)
    retry_after = max(1, 60 - now.second)

    try:
        r = redis_client if redis_client is not None else get_redis()
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, _RPM_WINDOW_TTL_SECONDS)
        results = await pipe.execute()
        count = int(results[0])
    except Exception as exc:
        logger.warning("RPM check unavailable in Valkey (failing open): %s", type(exc).__name__)
        return

    if count > rpm_limit:
        raise HTTPException(
            status_code=429,
            detail={
                "error": {
                    "message": f"Rate limit exceeded ({rpm_limit} requests per minute).",
                    "type": "rate_limit_error",
                    "code": "rpm_limit_exceeded",
                }
            },
            headers={"Retry-After": str(retry_after)},
        )


async def _hydrate_budget_counters(team_id: str, redis_client: Any) -> Tuple[Decimal, int]:
    """Read spend/token counters from Valkey, hydrating from Postgres traces on miss."""
    inr_key = _budget_inr_key(team_id)
    tok_key = _budget_tokens_key(team_id)

    inr_raw, tok_raw = await redis_client.mget(inr_key, tok_key)
    if inr_raw is not None and tok_raw is not None:
        return Decimal(str(inr_raw)), int(float(tok_raw))

    spent_inr = Decimal("0")
    spent_tokens = 0
    try:
        pool = get_db_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT
                    COALESCE(SUM(cost_inr), 0) AS spent_inr,
                    COALESCE(SUM(total_tokens), 0) AS spent_tokens
                FROM traces
                WHERE team_id = $1::uuid
                """,
                team_id,
            )
            if row is not None:
                spent_inr = Decimal(str(row["spent_inr"] or 0))
                spent_tokens = int(row["spent_tokens"] or 0)
    except Exception as exc:
        logger.warning("Budget DB hydration skipped for team %s: %s", team_id, type(exc).__name__)

    pipe = redis_client.pipeline()
    pipe.set(inr_key, str(spent_inr), ex=_BUDGET_CACHE_TTL_SECONDS, nx=True)
    pipe.set(tok_key, str(spent_tokens), ex=_BUDGET_CACHE_TTL_SECONDS, nx=True)
    await pipe.execute()

    # Re-read in case a concurrent request incremented between mget and set nx
    inr_raw, tok_raw = await redis_client.mget(inr_key, tok_key)
    return (
        Decimal(str(inr_raw)) if inr_raw is not None else spent_inr,
        int(float(tok_raw)) if tok_raw is not None else spent_tokens,
    )


async def check_budget_limits(
    team_id: str,
    budget_inr: Decimal,
    token_budget: int,
    redis_client: Optional[Any] = None,
) -> None:
    """Reject requests with HTTP 429 when team INR or token budget is exhausted."""
    try:
        r = redis_client if redis_client is not None else get_redis()
        spent_inr, spent_tokens = await _hydrate_budget_counters(team_id, r)
    except Exception as exc:
        logger.warning("Budget check unavailable in Valkey (failing open): %s", type(exc).__name__)
        return

    if budget_inr >= Decimal("0") and spent_inr >= budget_inr:
        raise HTTPException(
            status_code=429,
            detail={
                "error": {
                    "message": f"Team INR budget exhausted (spent ₹{spent_inr:.4f} / limit ₹{budget_inr:.4f}).",
                    "type": "insufficient_quota",
                    "code": "budget_exceeded",
                }
            },
        )

    if token_budget >= 0 and spent_tokens >= token_budget:
        raise HTTPException(
            status_code=429,
            detail={
                "error": {
                    "message": f"Team token budget exhausted (used {spent_tokens} / limit {token_budget}).",
                    "type": "insufficient_quota",
                    "code": "token_budget_exceeded",
                }
            },
        )


def extract_usage(response_json: Dict[str, Any]) -> Tuple[int, int, int]:
    """Extract (prompt_tokens, completion_tokens, total_tokens) from OpenAI JSON."""
    usage = response_json.get("usage")
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt_tokens = max(0, int(usage.get("prompt_tokens") or 0))
    completion_tokens = max(0, int(usage.get("completion_tokens") or 0))
    total_raw = usage.get("total_tokens")
    total_tokens = max(0, int(total_raw)) if total_raw is not None else (prompt_tokens + completion_tokens)
    return prompt_tokens, completion_tokens, total_tokens


async def record_usage(
    team_id: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: Optional[int] = None,
    redis_client: Optional[Any] = None,
) -> Decimal:
    """Compute exact INR cost and atomically increment Valkey spend/token counters."""
    safe_prompt = max(0, int(prompt_tokens or 0))
    safe_completion = max(0, int(completion_tokens or 0))
    safe_total = max(0, int(total_tokens)) if total_tokens is not None else (safe_prompt + safe_completion)
    cost_inr = calculate_cost_inr(model, safe_prompt, safe_completion)

    if safe_total == 0 and cost_inr == Decimal("0"):
        return cost_inr

    try:
        r = redis_client if redis_client is not None else get_redis()
        inr_key = _budget_inr_key(team_id)
        tok_key = _budget_tokens_key(team_id)

        # Ensure hydrated before incrementing so prior Postgres spend isn't lost
        await _hydrate_budget_counters(team_id, r)

        pipe = r.pipeline()
        pipe.incrbyfloat(inr_key, float(cost_inr))
        pipe.expire(inr_key, _BUDGET_CACHE_TTL_SECONDS)
        pipe.incrby(tok_key, safe_total)
        pipe.expire(tok_key, _BUDGET_CACHE_TTL_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.warning("Failed to record usage in Valkey for team %s: %s", team_id, type(exc).__name__)

    return cost_inr


async def track_sse_usage_stream(
    stream_iter: AsyncIterator[bytes],
    on_complete: Callable[[int, int, int], Coroutine[Any, Any, Any]],
) -> AsyncIterator[bytes]:
    """Zero-buffering SSE pass-through that captures final usage chunk counts."""
    buffer = ""
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0

    def _inspect_line(line: str) -> None:
        nonlocal prompt_tokens, completion_tokens, total_tokens
        if not line.startswith("data:"):
            return
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            return
        try:
            obj = json.loads(data_str)
        except Exception:
            return
        if isinstance(obj, dict) and isinstance(obj.get("usage"), dict):
            p, c, t = extract_usage(obj)
            if t > 0 or p > 0 or c > 0:
                prompt_tokens, completion_tokens, total_tokens = p, c, t

    try:
        async for chunk in stream_iter:
            yield chunk
            buffer += chunk.decode("utf-8", errors="ignore")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                _inspect_line(line.strip())
    finally:
        if buffer.strip():
            _inspect_line(buffer.strip())
        await on_complete(prompt_tokens, completion_tokens, total_tokens)
