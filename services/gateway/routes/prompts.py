"""M6 Prompt Registry (zero-deploy promotion) and Background Eval Runner API."""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from packages.shared.config import get_settings
from packages.shared.db import get_db_pool
from packages.shared.redis_client import get_redis
from services.worker.eval_runner import extract_variables, run_eval_job

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["prompts-and-evals"])

_ACTIVE_PROMPT_TTL_SECONDS = 300
_pending_eval_tasks: Set["asyncio.Task[Any]"] = set()


def _prompt_cache_key(name: str) -> str:
    return f"prompt:active:{name.strip()}"


class CreatePromptRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = ""


class CreateVersionRequest(BaseModel):
    template: str = Field(..., min_length=1)
    model: Optional[str] = None


class PromoteVersionRequest(BaseModel):
    version_id: str


class CreateDatasetRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    items: List[Dict[str, Any]] = Field(default_factory=list)


class RunEvalRequest(BaseModel):
    prompt_id: str
    dataset_id: str
    version_ids: List[str] = Field(..., min_length=1)
    models: List[str] = Field(..., min_length=1)


async def fetch_active_prompt(name: str) -> Optional[Dict[str, Any]]:
    """Read promoted prompt from Valkey cache first, falling back to Neon Postgres."""
    cache_key = _prompt_cache_key(name)
    try:
        r = get_redis()
        cached = await r.get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception as exc:
        logger.warning("Valkey prompt cache unavailable (%s); falling back to Postgres.", type(exc).__name__)

    pool = get_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                p.id::text AS prompt_id,
                p.name,
                p.description,
                pv.id::text AS version_id,
                pv.version,
                pv.template,
                pv.variables,
                pv.model
            FROM prompts p
            JOIN prompt_versions pv ON pv.id = p.active_version_id
            WHERE p.name = $1
            """,
            name.strip(),
        )
    if row is None:
        return None

    variables = row["variables"]
    if isinstance(variables, str):
        variables = json.loads(variables)
    payload = {
        "prompt_id": row["prompt_id"],
        "name": row["name"],
        "description": row["description"],
        "version_id": row["version_id"],
        "version": int(row["version"]),
        "template": row["template"],
        "variables": variables if isinstance(variables, list) else [],
        "model": row["model"],
    }
    try:
        await get_redis().set(cache_key, json.dumps(payload), ex=_ACTIVE_PROMPT_TTL_SECONDS)
    except Exception as exc:
        logger.warning("Failed to populate Valkey prompt cache: %s", type(exc).__name__)
    return payload


# --- Prompt Registry ---

@router.get("/prompts")
async def list_prompts() -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                p.id::text AS id,
                p.name,
                p.description,
                p.active_version_id::text AS active_version_id,
                p.created_at,
                pv.version AS active_version,
                pv.model AS active_model,
                (SELECT COUNT(*)::int FROM prompt_versions v WHERE v.prompt_id = p.id) AS version_count
            FROM prompts p
            LEFT JOIN prompt_versions pv ON pv.id = p.active_version_id
            ORDER BY p.created_at DESC
            """
        )
    prompts = [
        {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "active_version_id": r["active_version_id"],
            "active_version": int(r["active_version"]) if r["active_version"] is not None else None,
            "active_model": r["active_model"],
            "version_count": int(r["version_count"] or 0),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return JSONResponse(status_code=200, content={"prompts": prompts})


@router.post("/prompts")
async def create_prompt(body: CreatePromptRequest) -> JSONResponse:
    pool = get_db_pool()
    try:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO prompts (name, description)
                VALUES ($1, $2)
                RETURNING id::text, name, description, created_at
                """,
                body.name.strip(),
                body.description,
            )
    except Exception as exc:
        if "unique" in str(exc).lower():
            raise HTTPException(status_code=409, detail={"error": {"message": "Prompt name already exists."}}) from exc
        raise
    return JSONResponse(
        status_code=201,
        content={
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "active_version_id": None,
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        },
    )


@router.get("/prompts/active/{name}")
async def get_active_prompt(name: str) -> JSONResponse:
    """Return promoted prompt version (Valkey cache first, Postgres fallback)."""
    data = await fetch_active_prompt(name)
    if data is None:
        raise HTTPException(status_code=404, detail={"error": {"message": "Active prompt not found."}})
    return JSONResponse(status_code=200, content=data)


@router.get("/prompts/{prompt_id}/versions")
async def list_prompt_versions(prompt_id: str) -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        active_id = await conn.fetchval(
            "SELECT active_version_id::text FROM prompts WHERE id = $1::uuid",
            prompt_id,
        )
        rows = await conn.fetch(
            """
            SELECT id::text, version, template, variables, model, created_at
            FROM prompt_versions
            WHERE prompt_id = $1::uuid
            ORDER BY version DESC
            """,
            prompt_id,
        )
    versions = []
    for r in rows:
        variables = r["variables"]
        if isinstance(variables, str):
            variables = json.loads(variables)
        versions.append(
            {
                "id": r["id"],
                "version": int(r["version"]),
                "template": r["template"],
                "variables": variables if isinstance(variables, list) else [],
                "model": r["model"],
                "is_active": r["id"] == active_id,
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
        )
    return JSONResponse(status_code=200, content={"prompt_id": prompt_id, "versions": versions})


@router.post("/prompts/{prompt_id}/versions")
async def create_prompt_version(prompt_id: str, body: CreateVersionRequest) -> JSONResponse:
    variables = extract_variables(body.template)
    pool = get_db_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            exists = await conn.fetchval("SELECT 1 FROM prompts WHERE id = $1::uuid", prompt_id)
            if not exists:
                raise HTTPException(status_code=404, detail={"error": {"message": "Prompt not found."}})
            next_ver = int(
                await conn.fetchval(
                    "SELECT COALESCE(MAX(version), 0) + 1 FROM prompt_versions WHERE prompt_id = $1::uuid",
                    prompt_id,
                )
            )
            row = await conn.fetchrow(
                """
                INSERT INTO prompt_versions (prompt_id, version, template, variables, model)
                VALUES ($1::uuid, $2, $3, $4::jsonb, $5)
                RETURNING id::text, version, template, variables, model, created_at
                """,
                prompt_id,
                next_ver,
                body.template,
                json.dumps(variables),
                body.model,
            )
    return JSONResponse(
        status_code=201,
        content={
            "id": row["id"],
            "prompt_id": prompt_id,
            "version": int(row["version"]),
            "template": row["template"],
            "variables": variables,
            "model": row["model"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        },
    )


@router.post("/prompts/{prompt_id}/promote")
async def promote_prompt_version(prompt_id: str, body: PromoteVersionRequest) -> JSONResponse:
    """Promote a prompt version with zero deploy and refresh Valkey cache immediately."""
    pool = get_db_pool()
    async with pool.acquire() as conn:
        ver_row = await conn.fetchrow(
            """
            SELECT
                p.id::text AS prompt_id,
                p.name,
                p.description,
                pv.id::text AS version_id,
                pv.version,
                pv.template,
                pv.variables,
                pv.model
            FROM prompts p
            JOIN prompt_versions pv ON pv.prompt_id = p.id
            WHERE p.id = $1::uuid AND pv.id = $2::uuid
            """,
            prompt_id,
            body.version_id,
        )
        if ver_row is None:
            raise HTTPException(
                status_code=404,
                detail={"error": {"message": "Prompt or version not found for promotion."}},
            )
        await conn.execute(
            "UPDATE prompts SET active_version_id = $2::uuid WHERE id = $1::uuid",
            prompt_id,
            body.version_id,
        )

    variables = ver_row["variables"]
    if isinstance(variables, str):
        variables = json.loads(variables)
    payload = {
        "prompt_id": ver_row["prompt_id"],
        "name": ver_row["name"],
        "description": ver_row["description"],
        "version_id": ver_row["version_id"],
        "version": int(ver_row["version"]),
        "template": ver_row["template"],
        "variables": variables if isinstance(variables, list) else [],
        "model": ver_row["model"],
    }
    try:
        await get_redis().set(_prompt_cache_key(ver_row["name"]), json.dumps(payload), ex=_ACTIVE_PROMPT_TTL_SECONDS)
    except Exception as exc:
        logger.warning("Failed to refresh Valkey active prompt cache: %s", type(exc).__name__)

    return JSONResponse(status_code=200, content={"promoted": True, **payload})


# --- Eval Datasets & Runs ---

@router.get("/evals/datasets")
async def list_eval_datasets() -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id::text, name, items, created_at FROM eval_datasets ORDER BY created_at DESC"
        )
    datasets = []
    for r in rows:
        items = r["items"]
        if isinstance(items, str):
            items = json.loads(items)
        datasets.append(
            {
                "id": r["id"],
                "name": r["name"],
                "item_count": len(items) if isinstance(items, list) else 0,
                "items": items if isinstance(items, list) else [],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
        )
    return JSONResponse(status_code=200, content={"datasets": datasets})


@router.post("/evals/datasets")
async def create_eval_dataset(body: CreateDatasetRequest) -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO eval_datasets (name, items)
            VALUES ($1, $2::jsonb)
            RETURNING id::text, name, created_at
            """,
            body.name.strip(),
            json.dumps(body.items),
        )
    return JSONResponse(
        status_code=201,
        content={
            "id": row["id"],
            "name": row["name"],
            "item_count": len(body.items),
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        },
    )


@router.post("/evals/run", status_code=202)
async def trigger_eval_run(body: RunEvalRequest, request: Request) -> JSONResponse:
    """Create eval_runs row and launch background comparison job (returns 202 immediately)."""
    pool = get_db_pool()
    config = {"version_ids": body.version_ids, "models": body.models}
    async with pool.acquire() as conn:
        run_id = await conn.fetchval(
            """
            INSERT INTO eval_runs (prompt_id, dataset_id, status, config, results)
            VALUES ($1::uuid, $2::uuid, 'running', $3::jsonb, '{}'::jsonb)
            RETURNING id::text
            """,
            body.prompt_id,
            body.dataset_id,
            json.dumps(config),
        )

    settings = get_settings()
    task = asyncio.create_task(
        run_eval_job(
            run_id=run_id,
            prompt_id=body.prompt_id,
            dataset_id=body.dataset_id,
            version_ids=body.version_ids,
            models=body.models,
            http_client=request.app.state.http_client,
            providers=request.app.state.providers,
            settings=settings,
        )
    )
    _pending_eval_tasks.add(task)
    task.add_done_callback(_pending_eval_tasks.discard)

    return JSONResponse(status_code=202, content={"run_id": run_id, "status": "running", "config": config})


@router.get("/evals/runs")
async def list_eval_runs() -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                r.id::text, r.prompt_id::text, p.name AS prompt_name,
                r.dataset_id::text, d.name AS dataset_name,
                r.status, r.config, r.results, r.created_at
            FROM eval_runs r
            LEFT JOIN prompts p ON p.id = r.prompt_id
            LEFT JOIN eval_datasets d ON d.id = r.dataset_id
            ORDER BY r.created_at DESC
            LIMIT 50
            """
        )
    runs = []
    for r in rows:
        cfg = json.loads(r["config"]) if isinstance(r["config"], str) else (r["config"] or {})
        res = json.loads(r["results"]) if isinstance(r["results"], str) else (r["results"] or {})
        runs.append(
            {
                "id": r["id"],
                "prompt_id": r["prompt_id"],
                "prompt_name": r["prompt_name"],
                "dataset_id": r["dataset_id"],
                "dataset_name": r["dataset_name"],
                "status": r["status"],
                "config": cfg,
                "results": res,
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
        )
    return JSONResponse(status_code=200, content={"runs": runs})


@router.get("/evals/runs/{run_id}")
async def get_eval_run(run_id: str) -> JSONResponse:
    pool = get_db_pool()
    async with pool.acquire() as conn:
        r = await conn.fetchrow(
            """
            SELECT
                r.id::text, r.prompt_id::text, p.name AS prompt_name,
                r.dataset_id::text, d.name AS dataset_name,
                r.status, r.config, r.results, r.created_at
            FROM eval_runs r
            LEFT JOIN prompts p ON p.id = r.prompt_id
            LEFT JOIN eval_datasets d ON d.id = r.dataset_id
            WHERE r.id = $1::uuid
            """,
            run_id,
        )
    if r is None:
        raise HTTPException(status_code=404, detail={"error": {"message": "Eval run not found."}})
    cfg = json.loads(r["config"]) if isinstance(r["config"], str) else (r["config"] or {})
    res = json.loads(r["results"]) if isinstance(r["results"], str) else (r["results"] or {})
    return JSONResponse(
        status_code=200,
        content={
            "id": r["id"],
            "prompt_id": r["prompt_id"],
            "prompt_name": r["prompt_name"],
            "dataset_id": r["dataset_id"],
            "dataset_name": r["dataset_name"],
            "status": r["status"],
            "config": cfg,
            "results": res,
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        },
    )
