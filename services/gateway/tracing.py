"""Non-blocking Valkey Streams trace producer (M7 hot-path exit)."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import logging
from typing import Any, Dict, Optional, Set

from packages.shared.config import get_settings
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)

_TRACE_STREAM_MAXLEN = 10_000
_XADD_TIMEOUT_SECONDS = 1.0

# Keep strong references to fire-and-forget tasks until completion
_pending_trace_tasks: Set["asyncio.Task[Any]"] = set()


@dataclass(frozen=True)
class TraceEvent:
    """Sanitized request trace metadata matching Neon `traces` table (no raw PII)."""

    team_id: Optional[str]
    api_key_id: Optional[str]
    route: str
    model_requested: str
    model_used: str
    provider: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_inr: Decimal = Decimal("0")
    latency_ms: int = 0
    ttft_ms: Optional[int] = None
    status_code: int = 200
    error_type: Optional[str] = None
    cache_hit: bool = False
    fallback_used: bool = False
    pii_redacted: bool = False
    is_shadow: bool = False
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_stream_fields(self) -> Dict[str, str]:
        return {
            "team_id": self.team_id or "",
            "api_key_id": self.api_key_id or "",
            "route": self.route or "",
            "model_requested": self.model_requested or "",
            "model_used": self.model_used or "",
            "provider": self.provider or "",
            "prompt_tokens": str(max(0, int(self.prompt_tokens))),
            "completion_tokens": str(max(0, int(self.completion_tokens))),
            "total_tokens": str(max(0, int(self.total_tokens))),
            "cost_inr": f"{Decimal(str(self.cost_inr)):.6f}",
            "latency_ms": str(max(0, int(self.latency_ms))),
            "ttft_ms": "" if self.ttft_ms is None else str(max(0, int(self.ttft_ms))),
            "status_code": str(int(self.status_code)),
            "error_type": self.error_type or "",
            "cache_hit": "1" if self.cache_hit else "0",
            "fallback_used": "1" if self.fallback_used else "0",
            "pii_redacted": "1" if self.pii_redacted else "0",
            "is_shadow": "1" if self.is_shadow else "0",
            "created_at": self.created_at,
        }


async def _xadd_safe(
    event: TraceEvent,
    stream_name: str,
    redis_client: Optional[Any] = None,
) -> None:
    try:
        r = redis_client if redis_client is not None else get_redis()
        await asyncio.wait_for(
            r.xadd(
                stream_name,
                event.to_stream_fields(),
                maxlen=_TRACE_STREAM_MAXLEN,
                approximate=True,
            ),
            timeout=_XADD_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning("Trace XADD dropped (%s): route=%s status=%s", type(exc).__name__, event.route, event.status_code)


def enqueue_trace_event(
    event: TraceEvent,
    stream_name: Optional[str] = None,
    redis_client: Optional[Any] = None,
) -> None:
    """Fire-and-forget enqueue onto Valkey Streams; never blocks request hot path."""
    target_stream = stream_name or get_settings().trace_stream_name
    try:
        task = asyncio.create_task(_xadd_safe(event, target_stream, redis_client=redis_client))
    except RuntimeError:
        logger.debug("No running event loop for trace enqueue.")
        return
    _pending_trace_tasks.add(task)
    task.add_done_callback(_pending_trace_tasks.discard)
