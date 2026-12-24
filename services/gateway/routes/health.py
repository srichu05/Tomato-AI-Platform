"""Health check route verifying Valkey (PING) and Postgres (SELECT 1)."""

import asyncio
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from packages.shared.config import get_settings
from packages.shared.db import check_db_health
from packages.shared.models import HealthResponse
from packages.shared.redis_client import check_redis_health
from services.gateway.circuit_breaker import CircuitBreaker

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/circuit-breakers")
async def circuit_breakers_status() -> JSONResponse:
    """Read-only Valkey circuit breaker state snapshot for active providers."""
    settings = get_settings()
    cb = CircuitBreaker(settings)
    providers = settings.active_providers()
    status = await cb.get_status(providers)
    return JSONResponse(status_code=200, content={"providers": status})


@router.get("/health", response_model=HealthResponse)
async def health_check() -> JSONResponse:
    settings = get_settings()
    redis_res, db_res = await asyncio.gather(
        check_redis_health(),
        check_db_health(),
        return_exceptions=True,
    )

    redis_ok = redis_res is True
    db_ok = db_res is True

    if not redis_ok:
        logger.warning("Health check redis failure: %s", type(redis_res).__name__)
    if not db_ok:
        logger.warning("Health check postgres failure: %s", type(db_res).__name__)

    overall_ok = redis_ok and db_ok
    payload = HealthResponse(
        status="ok" if overall_ok else "degraded",
        redis="ok" if redis_ok else "error",
        postgres="ok" if db_ok else "error",
        providers=settings.active_providers(),
        in_process_worker=settings.run_in_process_worker,
    )
    return JSONResponse(
        status_code=200 if overall_ok else 503,
        content=payload.model_dump(),
    )
