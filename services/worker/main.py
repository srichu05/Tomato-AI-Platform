"""Async Valkey Streams trace consumer (M7).

Shared by both deployment modes:
- RUN_IN_PROCESS_WORKER=true (Render Free): spawned inside FastAPI lifespan (`manage_pools=False`).
- RUN_IN_PROCESS_WORKER=false (local / docker-compose): run standalone (`manage_pools=True`).
"""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import logging
import os
import socket
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from packages.shared.config import get_settings
from packages.shared.db import close_db_pool, get_db_pool, init_db_pool
from packages.shared.redis_client import close_redis, get_redis, init_redis

logger = logging.getLogger(__name__)

CONSUMER_GROUP = "tomato_workers"

_INSERT_TRACE_SQL = """
INSERT INTO traces (
    team_id,
    api_key_id,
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
)
VALUES (
    $1, $2, $3, $4, $5, $6,
    $7, $8, $9, $10, $11, $12,
    $13, $14, $15, $16, $17, $18, $19
)
"""


def _parse_optional_uuid(value: Any) -> Optional[str]:
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return str(UUID(s))
    except ValueError:
        return None


def _parse_bool(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes")


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value)))
    except Exception:
        return default


def _parse_optional_int(value: Any) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(float(str(value)))
    except Exception:
        return None


def _parse_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value or "0"))
    except Exception:
        return Decimal("0")


def _parse_datetime(value: Any) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return datetime.now(timezone.utc)


def parse_trace_fields(fields: Dict[str, Any]) -> Tuple[Any, ...]:
    """Convert raw Valkey Stream string dict into Postgres `traces` INSERT tuple."""
    return (
        _parse_optional_uuid(fields.get("team_id")),
        _parse_optional_uuid(fields.get("api_key_id")),
        str(fields.get("route") or ""),
        str(fields.get("model_requested") or ""),
        str(fields.get("model_used") or ""),
        str(fields.get("provider") or ""),
        _parse_int(fields.get("prompt_tokens"), 0),
        _parse_int(fields.get("completion_tokens"), 0),
        _parse_int(fields.get("total_tokens"), 0),
        _parse_decimal(fields.get("cost_inr")),
        _parse_int(fields.get("latency_ms"), 0),
        _parse_optional_int(fields.get("ttft_ms")),
        _parse_int(fields.get("status_code"), 200),
        str(fields.get("error_type")).strip() or None if fields.get("error_type") else None,
        _parse_bool(fields.get("cache_hit")),
        _parse_bool(fields.get("fallback_used")),
        _parse_bool(fields.get("pii_redacted")),
        _parse_bool(fields.get("is_shadow")),
        _parse_datetime(fields.get("created_at")),
    )


async def ensure_consumer_group(
    redis_client: Any,
    stream_name: str,
    group_name: str = CONSUMER_GROUP,
) -> None:
    """Create Valkey Streams consumer group idempotently (ignores BUSYGROUP)."""
    try:
        await redis_client.xgroup_create(
            name=stream_name,
            groupname=group_name,
            id="0",
            mkstream=True,
        )
    except Exception as exc:
        if "BUSYGROUP" in str(exc).upper():
            return
        raise


async def drain_batch(
    redis_client: Any,
    db_pool: Any,
    stream_name: str,
    consumer_name: str,
    group_name: str = CONSUMER_GROUP,
    count: int = 50,
    block_ms: int = 5000,
) -> int:
    """Read up to `count` stream entries, bulk-insert into Postgres, then XACK."""
    response = await redis_client.xreadgroup(
        groupname=group_name,
        consumername=consumer_name,
        streams={stream_name: ">"},
        count=count,
        block=block_ms,
    )
    if not response:
        return 0

    msg_ids: List[str] = []
    rows: List[Tuple[Any, ...]] = []
    for _stream, entries in response:
        for msg_id, fields in entries:
            msg_ids.append(msg_id)
            rows.append(parse_trace_fields(fields))

    if not rows:
        return 0

    async with db_pool.acquire() as conn:
        async with conn.transaction():
            await conn.executemany(_INSERT_TRACE_SQL, rows)

    await redis_client.xack(stream_name, group_name, *msg_ids)
    return len(rows)


async def run_worker(manage_pools: bool = False) -> None:
    """Long-polling Valkey Streams consumer loop shared by gateway and standalone worker."""
    settings = get_settings()
    stream_name = settings.trace_stream_name
    consumer_name = f"{socket.gethostname()}-{os.getpid()}"

    if manage_pools:
        await init_db_pool()
        await init_redis()

    try:
        redis_client = get_redis()
        db_pool = get_db_pool()
        await ensure_consumer_group(redis_client, stream_name, CONSUMER_GROUP)
        logger.info("Trace worker started: stream=%s group=%s consumer=%s", stream_name, CONSUMER_GROUP, consumer_name)

        while True:
            try:
                count = await drain_batch(
                    redis_client=redis_client,
                    db_pool=db_pool,
                    stream_name=stream_name,
                    consumer_name=consumer_name,
                    group_name=CONSUMER_GROUP,
                    count=50,
                    block_ms=5000,
                )
                if count:
                    logger.debug("Flushed %d trace(s) to Postgres.", count)
            except asyncio.CancelledError:
                logger.info("Trace worker stopping cleanly.")
                raise
            except Exception as exc:
                logger.warning("Trace worker batch error (%s); retrying shortly.", type(exc).__name__)
                await asyncio.sleep(2.0)
    finally:
        if manage_pools:
            await close_redis()
            await close_db_pool()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run_worker(manage_pools=True))


if __name__ == "__main__":
    main()
