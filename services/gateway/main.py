"""FastAPI entrypoint for Tomato AI Platform Gateway (data plane)."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from typing import Dict

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from packages.shared.config import Settings, get_settings
from packages.shared.db import close_db_pool, init_db_pool
from packages.shared.redis_client import close_redis, init_redis
from services.gateway.providers.base import BaseProviderAdapter
from services.gateway.providers.gemini import GeminiProvider
from services.gateway.providers.groq import GroqProvider
from services.gateway.routes import (
    agent,
    chat,
    control_plane,
    eval_hooks,
    health,
    observability,
    prompts,
)
from services.worker.main import run_worker

logger = logging.getLogger(__name__)


def build_providers(settings: Settings) -> Dict[str, BaseProviderAdapter]:
    """Instantiate adapters only for active, configured providers."""
    registry: Dict[str, BaseProviderAdapter] = {}
    if settings.groq_api_key.strip():
        registry["groq"] = GroqProvider(
            api_key=settings.groq_api_key,
            base_url=settings.groq_base_url,
        )
    if settings.gemini_api_key.strip():
        registry["gemini"] = GeminiProvider(
            api_key=settings.gemini_api_key,
            base_url=settings.gemini_base_url,
        )
    return registry


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker_task = None
        await init_db_pool()
        await init_redis()

        http_client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            timeout=httpx.Timeout(settings.request_timeout_seconds),
        )
        app.state.http_client = http_client
        app.state.providers = build_providers(settings)
        logger.info("Gateway started with active providers: %s", list(app.state.providers.keys()))

        if settings.run_in_process_worker:
            logger.info("RUN_IN_PROCESS_WORKER=true: starting Valkey trace worker in-process.")
            worker_task = asyncio.create_task(run_worker(manage_pools=False))

        try:
            yield
        finally:
            if worker_task is not None:
                worker_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker_task
            await http_client.aclose()
            await close_redis()
            await close_db_pool()
            logger.info("Gateway shutdown complete.")

    app = FastAPI(
        title="Tomato AI Platform Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Tomato-Provider",
            "X-Tomato-Model",
            "X-Tomato-Fallback",
            "X-Tomato-Latency-Ms",
            "X-Tomato-Cost-INR",
            "X-Tomato-Cache",
            "X-Tomato-Cache-Similarity",
            "X-Tomato-PII-Redacted",
            "X-Tomato-Schema-Repaired",
            "Retry-After",
        ],
    )

    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(observability.router)
    app.include_router(control_plane.router)
    app.include_router(prompts.router)
    app.include_router(agent.router)
    if settings.enable_eval_hooks:
        app.include_router(eval_hooks.router)
        logger.info("Automated eval hooks enabled at /api/eval/*")

    return app


app = create_app()
