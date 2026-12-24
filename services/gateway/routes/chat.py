"""OpenAI-compatible /v1/chat/completions endpoint (M1 + M2 + M3 + M5)."""

import asyncio
from decimal import Decimal
import logging
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from packages.shared.config import Settings, get_settings
from packages.shared.models import AuthenticatedKey, ChatCompletionRequest
from packages.shared.pricing import calculate_cost_inr
from services.gateway.auth import get_authenticated_key
from services.gateway.circuit_breaker import CircuitBreaker
from services.gateway.guardrails import (
    build_repair_messages,
    check_blocked_topics,
    extract_json_schema,
    redact_messages,
    validate_json_output,
)
from services.gateway.limits import (
    check_budget_limits,
    check_rpm_limit,
    extract_usage,
    record_usage,
    track_sse_usage_stream,
)
from services.gateway.providers.base import BaseProviderAdapter, ProviderError
from services.gateway.routing import (
    Candidate,
    compute_backoff_seconds,
    parse_chaos_header,
    resolve_candidates,
)

logger = logging.getLogger(__name__)
router = APIRouter()


async def _execute_non_stream(
    candidates: List[Candidate],
    providers: Dict[str, BaseProviderAdapter],
    http_client: httpx.AsyncClient,
    base_body: Dict[str, Any],
    settings: Settings,
    cb: CircuitBreaker,
    chaos_providers: set,
) -> Tuple[Dict[str, Any], int, Candidate, bool]:
    """Try candidate chain with chaos isolation, circuit breaker, and jittered retries."""
    fallback_used = False
    last_error: Optional[ProviderError] = None

    for idx, candidate in enumerate(candidates):
        if idx > 0:
            fallback_used = True

        # Per-request chaos header: fail immediately without poisoning global circuit breaker
        if candidate.provider.lower() in chaos_providers:
            logger.info("Chaos injection forcing %s to fail for this request only.", candidate.provider)
            last_error = ProviderError(
                candidate.provider, 503, f"Chaos injected failure for {candidate.provider}", retryable=True
            )
            fallback_used = True
            continue

        if not await cb.allow_request(candidate.provider):
            logger.info("Circuit breaker skipping open provider: %s", candidate.provider)
            last_error = ProviderError(
                candidate.provider, 503, f"Circuit breaker open for {candidate.provider}", retryable=True
            )
            fallback_used = True
            continue

        adapter = providers[candidate.provider]
        body = dict(base_body)
        body["model"] = candidate.model

        for attempt in range(settings.max_retries + 1):
            try:
                data, status_code = await adapter.chat_completion(
                    client=http_client,
                    payload=body,
                    timeout=settings.request_timeout_seconds,
                )
                await cb.record_success(candidate.provider)
                return data, status_code, candidate, fallback_used
            except ProviderError as exc:
                last_error = exc
                if not exc.retryable:
                    raise HTTPException(
                        status_code=exc.status_code,
                        detail={
                            "error": {
                                "message": exc.message,
                                "type": "upstream_error",
                                "provider": exc.provider,
                            }
                        },
                    ) from exc

                await cb.record_failure(candidate.provider)
                if attempt < settings.max_retries:
                    await asyncio.sleep(compute_backoff_seconds(attempt))
                else:
                    logger.warning(
                        "Provider %s exhausted retries (%s); failing over if available.",
                        candidate.provider,
                        exc.status_code,
                    )
                    fallback_used = True

    err_status = last_error.status_code if last_error is not None else 503
    if err_status < 500 and err_status != 429:
        err_status = 503
    err_msg = last_error.message if last_error is not None else "All upstream providers failed."
    raise HTTPException(
        status_code=err_status,
        detail={
            "error": {
                "message": err_msg,
                "type": "upstream_error",
                "code": "all_providers_failed",
            }
        },
    )


async def _execute_open_stream(
    candidates: List[Candidate],
    providers: Dict[str, BaseProviderAdapter],
    http_client: httpx.AsyncClient,
    base_body: Dict[str, Any],
    settings: Settings,
    cb: CircuitBreaker,
    chaos_providers: set,
) -> Tuple[AsyncIterator[bytes], Candidate, bool]:
    """Open SSE stream with retry/failover strictly BEFORE first byte is emitted."""
    fallback_used = False
    last_error: Optional[ProviderError] = None

    for idx, candidate in enumerate(candidates):
        if idx > 0:
            fallback_used = True

        if candidate.provider.lower() in chaos_providers:
            logger.info("Chaos injection forcing %s to fail for this stream request only.", candidate.provider)
            last_error = ProviderError(
                candidate.provider, 503, f"Chaos injected failure for {candidate.provider}", retryable=True
            )
            fallback_used = True
            continue

        if not await cb.allow_request(candidate.provider):
            logger.info("Circuit breaker skipping open provider for stream: %s", candidate.provider)
            last_error = ProviderError(
                candidate.provider, 503, f"Circuit breaker open for {candidate.provider}", retryable=True
            )
            fallback_used = True
            continue

        adapter = providers[candidate.provider]
        body = dict(base_body)
        body["model"] = candidate.model

        for attempt in range(settings.max_retries + 1):
            try:
                _, stream_iter = await adapter.open_stream(
                    client=http_client,
                    payload=body,
                    timeout=settings.request_timeout_seconds,
                )
                await cb.record_success(candidate.provider)
                return stream_iter, candidate, fallback_used
            except ProviderError as exc:
                last_error = exc
                if not exc.retryable:
                    raise HTTPException(
                        status_code=exc.status_code,
                        detail={
                            "error": {
                                "message": exc.message,
                                "type": "upstream_error",
                                "provider": exc.provider,
                            }
                        },
                    ) from exc

                await cb.record_failure(candidate.provider)
                if attempt < settings.max_retries:
                    await asyncio.sleep(compute_backoff_seconds(attempt))
                else:
                    fallback_used = True

    err_status = last_error.status_code if last_error is not None else 503
    if err_status < 500 and err_status != 429:
        err_status = 503
    err_msg = last_error.message if last_error is not None else "All upstream providers failed."
    raise HTTPException(
        status_code=err_status,
        detail={
            "error": {
                "message": err_msg,
                "type": "upstream_error",
                "code": "all_providers_failed",
            }
        },
    )


def _extract_assistant_content(data: Dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    return content if isinstance(content, str) else ""


def _set_assistant_content(data: Dict[str, Any], content: str) -> None:
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].setdefault("message", {"role": "assistant"})
        msg["content"] = content


@router.post("/v1/chat/completions")
async def chat_completions(
    payload: ChatCompletionRequest,
    request: Request,
    auth: AuthenticatedKey = Depends(get_authenticated_key),
):
    settings = get_settings()
    providers: Dict[str, BaseProviderAdapter] = request.app.state.providers
    http_client: httpx.AsyncClient = request.app.state.http_client

    # 1. Auth already resolved via Depends(get_authenticated_key)

    # 2. M3 — Per-key RPM & per-team INR/token budget checks
    await check_rpm_limit(auth.api_key_id, auth.rpm_limit)
    await check_budget_limits(auth.team_id, auth.budget_inr, auth.token_budget)

    # 3. M5 — Blocked topics check (before provider call)
    blocked = check_blocked_topics(payload.messages, auth.blocked_topics)
    if blocked is not None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "message": f"Request blocked by team policy (topic: {blocked}).",
                    "type": "policy_violation",
                    "code": "blocked_topic",
                }
            },
        )

    # 4. M5 — PII redaction (English + Bonus Hindi PII) before providers & logs
    sanitized_messages, pii_redacted, pii_types = redact_messages(payload.messages)
    if pii_redacted:
        logger.info("PII redacted before upstream call (categories=%s, team=%s)", pii_types, auth.team_id)

    # 5. M2 — Candidate routing, chaos header isolation, circuit breaker, retries/failover
    candidates = resolve_candidates(
        model_requested=payload.model,
        routing_policy=auth.routing_policy,
        active_providers=settings.active_providers(),
        providers=providers,
        settings=settings,
    )
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "message": "No LLM providers are configured.",
                    "type": "server_error",
                }
            },
        )

    chaos_providers = parse_chaos_header(request.headers.get("X-Tomato-Chaos"))
    cb = CircuitBreaker(settings)

    upstream_body: Dict[str, Any] = payload.model_dump(exclude_none=True)
    upstream_body["messages"] = sanitized_messages

    start = time.perf_counter()

    if payload.stream:
        stream_iter, winner, fallback_used = await _execute_open_stream(
            candidates=candidates,
            providers=providers,
            http_client=http_client,
            base_body=upstream_body,
            settings=settings,
            cb=cb,
            chaos_providers=chaos_providers,
        )

        async def _on_stream_complete(p_tok: int, c_tok: int, t_tok: int) -> None:
            await record_usage(
                team_id=auth.team_id,
                model=winner.model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
            )

        tracked_stream = track_sse_usage_stream(stream_iter, _on_stream_complete)
        handshake_ms = int((time.perf_counter() - start) * 1000)
        headers = {
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Tomato-Provider": winner.provider,
            "X-Tomato-Model": winner.model,
            "X-Tomato-Fallback": "true" if fallback_used else "false",
            "X-Tomato-Latency-Ms": str(handshake_ms),
            "X-Tomato-Cost-INR": "stream",
        }
        if pii_redacted:
            headers["X-Tomato-PII-Redacted"] = "true"
        return StreamingResponse(
            tracked_stream,
            media_type="text/event-stream",
            headers=headers,
        )

    # Non-streaming execution
    data, status_code, winner, fallback_used = await _execute_non_stream(
        candidates=candidates,
        providers=providers,
        http_client=http_client,
        base_body=upstream_body,
        settings=settings,
        cb=cb,
        chaos_providers=chaos_providers,
    )
    prompt_tokens, completion_tokens, total_tokens = extract_usage(data)
    total_cost_inr = calculate_cost_inr(winner.model, prompt_tokens, completion_tokens)
    schema_repaired = False

    # 6. M5 — JSON-schema validation with at most ONE automatic repair retry
    schema = extract_json_schema(payload.response_format)
    if schema is not None:
        raw_content = _extract_assistant_content(data)
        normalized_json, err_msg = validate_json_output(raw_content, schema)
        if err_msg is not None:
            logger.info("JSON schema validation failed; executing 1 automatic repair retry.")
            repair_body = dict(upstream_body)
            repair_body["messages"] = build_repair_messages(
                sanitized_messages, raw_content, err_msg, schema
            )
            repair_candidates = [winner] + [c for c in candidates if c.provider != winner.provider]
            repair_data, _, repair_winner, repair_fb = await _execute_non_stream(
                candidates=repair_candidates,
                providers=providers,
                http_client=http_client,
                base_body=repair_body,
                settings=settings,
                cb=cb,
                chaos_providers=chaos_providers,
            )
            if repair_fb:
                fallback_used = True
            rp, rc, rt = extract_usage(repair_data)
            prompt_tokens += rp
            completion_tokens += rc
            total_tokens += rt
            total_cost_inr += calculate_cost_inr(repair_winner.model, rp, rc)

            repaired_content = _extract_assistant_content(repair_data)
            repaired_json, repair_err = validate_json_output(repaired_content, schema)

            if repair_err is not None:
                # Record spend for both failed attempts before returning 422
                await record_usage(
                    team_id=auth.team_id,
                    model=winner.model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                )
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": {
                            "message": f"Model output failed JSON schema validation after repair retry: {repair_err}",
                            "type": "validation_error",
                            "code": "schema_validation_failed",
                        }
                    },
                )

            data = repair_data
            winner = repair_winner
            schema_repaired = True
            _set_assistant_content(data, repaired_json or repaired_content)
            data["usage"] = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            }
        elif normalized_json is not None:
            _set_assistant_content(data, normalized_json)

    # 7. M3 — Record accumulated usage & INR cost in Valkey and attach headers
    recorded_cost = await record_usage(
        team_id=auth.team_id,
        model=winner.model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
    )
    final_cost = total_cost_inr if schema_repaired else recorded_cost
    latency_ms = int((time.perf_counter() - start) * 1000)
    headers = {
        "X-Tomato-Provider": winner.provider,
        "X-Tomato-Model": winner.model,
        "X-Tomato-Fallback": "true" if fallback_used else "false",
        "X-Tomato-Latency-Ms": str(latency_ms),
        "X-Tomato-Cost-INR": f"{Decimal(str(final_cost)):.6f}",
    }
    if pii_redacted:
        headers["X-Tomato-PII-Redacted"] = "true"
    if schema_repaired:
        headers["X-Tomato-Schema-Repaired"] = "true"

    return JSONResponse(
        status_code=status_code,
        content=data,
        headers=headers,
    )
