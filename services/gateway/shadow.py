"""G3 Shadow Traffic — fire-and-forget candidate model comparison calls."""

import asyncio
import logging
import random
import time
from typing import Any, Dict, List, Optional, Set

import httpx

from packages.shared.config import Settings
from packages.shared.pricing import calculate_cost_inr
from services.gateway.limits import extract_usage
from services.gateway.providers.base import BaseProviderAdapter, ProviderError
from services.gateway.routing import Candidate
from services.gateway.tracing import TraceEvent, enqueue_trace_event

logger = logging.getLogger(__name__)

_pending_shadow_tasks: Set["asyncio.Task[Any]"] = set()


def resolve_shadow_target(
    header_value: Optional[str],
    providers: Dict[str, BaseProviderAdapter],
    settings: Settings,
) -> Optional[Candidate]:
    """Resolve optional shadow candidate from header or env sampling config."""
    # Explicit per-request override: X-Tomato-Shadow-Model: <provider>:<model>
    if header_value and ":" in header_value:
        prov, model = header_value.strip().split(":", 1)
        prov = prov.strip().lower()
        model = model.strip()
        if prov in providers and model:
            return Candidate(provider=prov, model=model)
        logger.warning("Ignoring unknown or unconfigured shadow target header: %s", header_value)
        return None

    # Config-based probabilistic shadow traffic
    if not settings.shadow_enabled:
        return None
    prov = settings.shadow_provider.strip().lower()
    model = settings.shadow_model.strip()
    if prov not in providers or not model:
        return None
    if random.random() >= settings.shadow_sample_rate:
        return None
    return Candidate(provider=prov, model=model)


async def _run_shadow_call(
    target: Candidate,
    adapter: BaseProviderAdapter,
    http_client: httpx.AsyncClient,
    sanitized_messages: List[Dict[str, Any]],
    base_body: Dict[str, Any],
    team_id: str,
    api_key_id: str,
    model_requested: str,
    pii_redacted: bool,
    timeout: float,
) -> None:
    """Execute shadow request without affecting primary response, RPM, or CB state."""
    body = dict(base_body)
    body["messages"] = sanitized_messages
    body["model"] = target.model
    body["stream"] = False
    body.pop("stream_options", None)

    start = time.perf_counter()
    try:
        data, status_code = await adapter.chat_completion(
            client=http_client,
            payload=body,
            timeout=timeout,
        )
        latency_ms = int((time.perf_counter() - start) * 1000)
        p_tok, c_tok, t_tok = extract_usage(data)
        cost_inr = calculate_cost_inr(target.model, p_tok, c_tok)
        enqueue_trace_event(
            TraceEvent(
                team_id=team_id,
                api_key_id=api_key_id,
                route="shadow",
                model_requested=model_requested,
                model_used=target.model,
                provider=target.provider,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                cost_inr=cost_inr,
                latency_ms=latency_ms,
                status_code=status_code,
                pii_redacted=pii_redacted,
                is_shadow=True,
            )
        )
    except ProviderError as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("Shadow call to %s failed (%s): %s", target.provider, exc.status_code, exc.message)
        enqueue_trace_event(
            TraceEvent(
                team_id=team_id,
                api_key_id=api_key_id,
                route="shadow",
                model_requested=model_requested,
                model_used=target.model,
                provider=target.provider,
                latency_ms=latency_ms,
                status_code=exc.status_code,
                error_type="shadow_upstream_error",
                pii_redacted=pii_redacted,
                is_shadow=True,
            )
        )
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("Shadow call unexpected error (%s)", type(exc).__name__)
        enqueue_trace_event(
            TraceEvent(
                team_id=team_id,
                api_key_id=api_key_id,
                route="shadow",
                model_requested=model_requested,
                model_used=target.model,
                provider=target.provider,
                latency_ms=latency_ms,
                status_code=500,
                error_type="shadow_error",
                pii_redacted=pii_redacted,
                is_shadow=True,
            )
        )


def schedule_shadow_call(
    target: Candidate,
    adapter: BaseProviderAdapter,
    http_client: httpx.AsyncClient,
    sanitized_messages: List[Dict[str, Any]],
    base_body: Dict[str, Any],
    team_id: str,
    api_key_id: str,
    model_requested: str,
    pii_redacted: bool,
    timeout: float,
) -> None:
    """Launch non-blocking shadow request on the event loop."""
    try:
        task = asyncio.create_task(
            _run_shadow_call(
                target=target,
                adapter=adapter,
                http_client=http_client,
                sanitized_messages=sanitized_messages,
                base_body=base_body,
                team_id=team_id,
                api_key_id=api_key_id,
                model_requested=model_requested,
                pii_redacted=pii_redacted,
                timeout=timeout,
            )
        )
    except RuntimeError:
        logger.debug("No running event loop for shadow call.")
        return
    _pending_shadow_tasks.add(task)
    task.add_done_callback(_pending_shadow_tasks.discard)
