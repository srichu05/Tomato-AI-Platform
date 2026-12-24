"""OpenAI-compatible /v1/chat/completions endpoint (M1 Gateway)."""

import time
from typing import Any, Dict, Tuple

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from packages.shared.config import Settings, get_settings
from packages.shared.models import AuthenticatedKey, ChatCompletionRequest
from services.gateway.auth import get_authenticated_key
from services.gateway.providers.base import BaseProviderAdapter, ProviderError

router = APIRouter()


def resolve_model_target(
    requested_model: str,
    routing_policy: str,
    providers: Dict[str, BaseProviderAdapter],
    settings: Settings,
) -> Tuple[BaseProviderAdapter, str]:
    """Resolve model name to (provider_adapter, concrete_model).

    Phase 1 uses a clean deterministic placeholder map; Phase 2 adds live
    routing policies, retries, circuit breakers, and X-Tomato-Chaos fallback.
    """
    if not providers:
        raise HTTPException(
            status_code=503,
            detail={"error": {"message": "No LLM providers are configured.", "type": "server_error"}},
        )

    model = (requested_model or "auto").strip()
    policy = (routing_policy or "cheapest").strip().lower()

    # 1. Explicit known model routing
    if model.lower() != "auto":
        for adapter in providers.values():
            if adapter.supports_model(model):
                return adapter, model

    # 2. Unknown / "auto" routing placeholder based on team policy
    if policy == "best_quality":
        preferred = [
            ("gemini", settings.gemini_default_model),
            ("groq", settings.groq_quality_model),
        ]
    elif policy == "fastest":
        preferred = [
            ("groq", settings.groq_fast_model),
            ("gemini", settings.gemini_default_model),
        ]
    else:  # "cheapest" or default
        preferred = [
            ("groq", settings.groq_fast_model),
            ("gemini", settings.gemini_default_model),
        ]

    for provider_name, target_model in preferred:
        if provider_name in providers:
            return providers[provider_name], target_model

    # 3. Last-resort first available configured provider
    first_name = next(iter(providers))
    fallback_model = (
        settings.groq_fast_model if first_name == "groq" else settings.gemini_default_model
    )
    return providers[first_name], fallback_model


@router.post("/v1/chat/completions")
async def chat_completions(
    payload: ChatCompletionRequest,
    request: Request,
    auth: AuthenticatedKey = Depends(get_authenticated_key),
):
    settings = get_settings()
    providers: Dict[str, BaseProviderAdapter] = request.app.state.providers
    http_client: httpx.AsyncClient = request.app.state.http_client

    adapter, target_model = resolve_model_target(
        requested_model=payload.model,
        routing_policy=auth.routing_policy,
        providers=providers,
        settings=settings,
    )

    upstream_body: Dict[str, Any] = payload.model_dump(exclude_none=True)
    upstream_body["model"] = target_model

    start = time.perf_counter()

    if payload.stream:
        try:
            _, stream_iter = await adapter.open_stream(
                client=http_client,
                payload=upstream_body,
                timeout=settings.request_timeout_seconds,
            )
        except ProviderError as exc:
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

        headers = {
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Tomato-Provider": adapter.name,
            "X-Tomato-Model": target_model,
        }
        return StreamingResponse(
            stream_iter,
            media_type="text/event-stream",
            headers=headers,
        )

    try:
        data, status_code = await adapter.chat_completion(
            client=http_client,
            payload=upstream_body,
            timeout=settings.request_timeout_seconds,
        )
    except ProviderError as exc:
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

    latency_ms = int((time.perf_counter() - start) * 1000)
    return JSONResponse(
        status_code=status_code,
        content=data,
        headers={
            "X-Tomato-Provider": adapter.name,
            "X-Tomato-Model": target_model,
            "X-Tomato-Latency-Ms": str(latency_ms),
        },
    )
