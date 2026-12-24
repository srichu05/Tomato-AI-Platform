"""Valkey-backed 3-state circuit breaker per LLM provider (M2)."""

import logging
import time
from typing import Any, Dict, List, Optional

from packages.shared.config import Settings
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)

_STATE_TTL_SECONDS = 3600
_PROBE_TTL_SECONDS = 30


def _state_key(provider: str) -> str:
    return f"cb:{provider}:state"


def _failures_key(provider: str) -> str:
    return f"cb:{provider}:failures"


def _open_until_key(provider: str) -> str:
    return f"cb:{provider}:open_until"


def _probe_key(provider: str) -> str:
    return f"cb:{provider}:half_open_inflight"


class CircuitBreaker:
    """Per-provider Valkey circuit breaker: closed -> open -> half_open -> closed.

    Per-request X-Tomato-Chaos failures MUST bypass this class entirely so
    global provider health is never poisoned by synthetic chaos injection.
    """

    def __init__(self, settings: Settings, redis_client: Optional[Any] = None) -> None:
        self.failure_threshold = settings.cb_failure_threshold
        self.cooldown_seconds = settings.cb_cooldown_seconds
        self.half_open_max_calls = settings.cb_half_open_max_calls
        self._redis_override = redis_client

    def _get_redis(self) -> Any:
        if self._redis_override is not None:
            return self._redis_override
        return get_redis()

    async def allow_request(self, provider: str) -> bool:
        """Return True if a request is allowed to attempt `provider`."""
        try:
            r = self._get_redis()
            state = await r.get(_state_key(provider))
            if not state or state == "closed":
                return True

            if state == "open":
                open_until_raw = await r.get(_open_until_key(provider))
                now = time.time()
                open_until = float(open_until_raw) if open_until_raw else 0.0
                if now < open_until:
                    return False

                # Cooldown elapsed -> move to half_open and reserve a probe slot
                pipe = r.pipeline()
                pipe.set(_state_key(provider), "half_open", ex=_STATE_TTL_SECONDS)
                pipe.delete(_probe_key(provider))
                await pipe.execute()
                inflight = int(await r.incr(_probe_key(provider)))
                await r.expire(_probe_key(provider), _PROBE_TTL_SECONDS)
                return inflight <= self.half_open_max_calls

            if state == "half_open":
                inflight = int(await r.incr(_probe_key(provider)))
                await r.expire(_probe_key(provider), _PROBE_TTL_SECONDS)
                if inflight > self.half_open_max_calls:
                    return False
                return True

            return True
        except Exception as exc:
            logger.warning("Circuit breaker allow check failed for %s (failing open): %s", provider, type(exc).__name__)
            return True

    async def record_success(self, provider: str) -> None:
        """Reset circuit breaker to closed on any real upstream success."""
        try:
            r = self._get_redis()
            pipe = r.pipeline()
            pipe.set(_state_key(provider), "closed", ex=_STATE_TTL_SECONDS)
            pipe.set(_failures_key(provider), "0", ex=_STATE_TTL_SECONDS)
            pipe.delete(_open_until_key(provider))
            pipe.delete(_probe_key(provider))
            await pipe.execute()
        except Exception as exc:
            logger.warning("Circuit breaker record_success failed for %s: %s", provider, type(exc).__name__)

    async def record_failure(self, provider: str) -> str:
        """Record a real upstream retryable failure and return resulting state."""
        try:
            r = self._get_redis()
            state = await r.get(_state_key(provider)) or "closed"
            failures = int(await r.incr(_failures_key(provider)))
            await r.expire(_failures_key(provider), _STATE_TTL_SECONDS)

            should_open = state == "half_open" or failures >= self.failure_threshold
            if should_open:
                open_until = time.time() + self.cooldown_seconds
                pipe = r.pipeline()
                pipe.set(_state_key(provider), "open", ex=_STATE_TTL_SECONDS)
                pipe.set(_open_until_key(provider), f"{open_until:.3f}", ex=self.cooldown_seconds + 60)
                pipe.delete(_probe_key(provider))
                await pipe.execute()
                return "open"

            await r.set(_state_key(provider), "closed", ex=_STATE_TTL_SECONDS)
            return "closed"
        except Exception as exc:
            logger.warning("Circuit breaker record_failure failed for %s: %s", provider, type(exc).__name__)
            return "closed"

    async def get_status(self, providers: List[str]) -> Dict[str, Dict[str, Any]]:
        """Read-only snapshot for GET /api/circuit-breakers."""
        snapshot: Dict[str, Dict[str, Any]] = {}
        now = time.time()
        for provider in providers:
            try:
                r = self._get_redis()
                state = await r.get(_state_key(provider)) or "closed"
                failures_raw = await r.get(_failures_key(provider))
                open_until_raw = await r.get(_open_until_key(provider))
                open_until = float(open_until_raw) if open_until_raw else None
                if state == "open" and open_until is not None and now >= open_until:
                    state = "half_open"
                snapshot[provider] = {
                    "state": state,
                    "failures": int(failures_raw) if failures_raw else 0,
                    "open_until": open_until,
                }
            except Exception as exc:
                logger.warning("Circuit breaker status read failed for %s: %s", provider, type(exc).__name__)
                snapshot[provider] = {
                    "state": "unknown",
                    "failures": 0,
                    "open_until": None,
                }
        return snapshot
