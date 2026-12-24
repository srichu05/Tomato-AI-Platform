"""M4 Semantic Cache backed by Neon pgvector + Gemini gemini-embedding-001 (768 dims)."""

import asyncio
from dataclasses import dataclass
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Set

import httpx

from packages.shared.config import Settings
from packages.shared.db import get_db_pool
from packages.shared.models import ChatCompletionRequest
from packages.shared.redis_client import get_redis

logger = logging.getLogger(__name__)

# Keep strong references to fire-and-forget tasks so GC never cancels them mid-flight
_pending_tasks: Set["asyncio.Task[Any]"] = set()


@dataclass(frozen=True)
class CacheHit:
    response_json: Dict[str, Any]
    model_used: str
    provider_used: str
    similarity: float


def _track_task(coro: Any) -> None:
    try:
        task = asyncio.create_task(coro)
    except RuntimeError:
        logger.debug("No running event loop for background cache task.")
        return
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)


def should_bypass_cache(
    payload: ChatCompletionRequest,
    chaos_providers: Set[str],
    cache_header: Optional[str],
    settings: Settings,
) -> bool:
    """Strictly bypass cache on any condition that risks wrong or stale answers."""
    if not settings.semantic_cache_enabled:
        return True
    if payload.stream:
        return True
    if payload.tools:
        return True
    if payload.response_format is not None:
        return True
    if payload.temperature is not None and payload.temperature > 0.2:
        return True
    if chaos_providers:
        return True
    if (cache_header or "").strip().lower() == "bypass":
        return True
    for msg in payload.messages:
        if msg.get("role") == "tool" or msg.get("tool_calls"):
            return True
    return False


def _extract_message_text(msg: Dict[str, Any]) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return " ".join(parts)
    return ""


def compute_system_prompt_hash(messages: List[Dict[str, Any]]) -> str:
    """Return SHA-256 hex digest of concatenated system prompts, or 'none'."""
    system_parts = [
        _extract_message_text(m).strip()
        for m in messages
        if m.get("role") == "system"
    ]
    combined = "\n".join(p for p in system_parts if p)
    if not combined:
        return "none"
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def build_cache_prompt_text(messages: List[Dict[str, Any]]) -> str:
    """Serialize non-system messages deterministically for embedding & storage."""
    parts: List[str] = []
    for msg in messages:
        role = str(msg.get("role") or "")
        if role == "system":
            continue
        text = _extract_message_text(msg).strip()
        if text:
            parts.append(f"{role}: {text}")
    return "\n".join(parts)


def format_pgvector(embedding: List[float]) -> str:
    """Format float vector as pgvector SQL text literal (no extra codec required)."""
    return "[" + ",".join(f"{float(x):.6f}" for x in embedding) + "]"


async def fetch_embedding(
    http_client: httpx.AsyncClient,
    text: str,
    settings: Settings,
) -> Optional[List[float]]:
    """Call Gemini native embedContent (768 dims) with short timeout; fail open."""
    if not text.strip() or not settings.gemini_api_key.strip():
        return None

    model = settings.gemini_embedding_model.strip()
    if model.startswith("models/"):
        model = model[len("models/") :]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"

    try:
        resp = await http_client.post(
            url,
            headers={
                "x-goog-api-key": settings.gemini_api_key.strip(),
                "Content-Type": "application/json",
            },
            json={
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": settings.gemini_embedding_dimensions,
            },
            timeout=settings.semantic_cache_embed_timeout_seconds,
        )
        if resp.status_code != 200:
            logger.warning("Embedding API returned HTTP %s; failing open as cache miss.", resp.status_code)
            return None
        data = resp.json()
        values = data.get("embedding", {}).get("values")
        if not isinstance(values, list) or len(values) != settings.gemini_embedding_dimensions:
            logger.warning("Unexpected embedding dimension; failing open as cache miss.")
            return None
        return [float(v) for v in values]
    except Exception as exc:
        logger.warning("Embedding lookup failed (%s); failing open as cache miss.", type(exc).__name__)
        return None


async def lookup_cache(
    team_id: str,
    system_prompt_hash: str,
    embedding: List[float],
    threshold: float,
    db_pool: Optional[Any] = None,
) -> Optional[CacheHit]:
    """Query pgvector cosine similarity strictly isolated by team_id + system_prompt_hash + TTL."""
    vec_literal = format_pgvector(embedding)
    try:
        pool = db_pool if db_pool is not None else get_db_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT
                    response_json,
                    model_used,
                    provider_used,
                    1 - (embedding <=> $1::vector) AS similarity
                FROM semantic_cache
                WHERE team_id = $2::uuid
                  AND system_prompt_hash = $3
                  AND expires_at > NOW()
                ORDER BY embedding <=> $1::vector
                LIMIT 1
                """,
                vec_literal,
                team_id,
                system_prompt_hash,
            )
    except Exception as exc:
        logger.warning("Semantic cache lookup failed (%s); failing open.", type(exc).__name__)
        return None

    if row is None:
        return None

    similarity = float(row["similarity"])
    if similarity < threshold:
        return None

    resp_raw = row["response_json"]
    response_json = json.loads(resp_raw) if isinstance(resp_raw, str) else dict(resp_raw)
    return CacheHit(
        response_json=response_json,
        model_used=str(row["model_used"] or ""),
        provider_used=str(row["provider_used"] or ""),
        similarity=similarity,
    )


async def store_cache_entry(
    team_id: str,
    system_prompt_hash: str,
    prompt_text: str,
    embedding: List[float],
    response_json: Dict[str, Any],
    model_used: str,
    provider_used: str,
    ttl_seconds: int,
    db_pool: Optional[Any] = None,
) -> None:
    """Persist cache entry asynchronously off the hot path."""
    vec_literal = format_pgvector(embedding)
    try:
        pool = db_pool if db_pool is not None else get_db_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO semantic_cache (
                    team_id,
                    system_prompt_hash,
                    prompt_text,
                    embedding,
                    response_json,
                    model_used,
                    provider_used,
                    expires_at
                )
                VALUES (
                    $1::uuid,
                    $2,
                    $3,
                    $4::vector,
                    $5::jsonb,
                    $6,
                    $7,
                    NOW() + make_interval(secs => $8)
                )
                """,
                team_id,
                system_prompt_hash,
                prompt_text,
                vec_literal,
                json.dumps(response_json),
                model_used,
                provider_used,
                int(ttl_seconds),
            )
    except Exception as exc:
        logger.warning("Failed to store semantic cache entry: %s", type(exc).__name__)


def schedule_cache_store(
    team_id: str,
    system_prompt_hash: str,
    prompt_text: str,
    embedding: List[float],
    response_json: Dict[str, Any],
    model_used: str,
    provider_used: str,
    ttl_seconds: int,
) -> None:
    """Fire-and-forget cache write so response latency is never impacted."""
    _track_task(
        store_cache_entry(
            team_id=team_id,
            system_prompt_hash=system_prompt_hash,
            prompt_text=prompt_text,
            embedding=embedding,
            response_json=response_json,
            model_used=model_used,
            provider_used=provider_used,
            ttl_seconds=ttl_seconds,
        )
    )


async def record_cache_metric(team_id: str, hit: bool, redis_client: Optional[Any] = None) -> None:
    """Atomically increment per-team and global cache hit/miss counters in Valkey."""
    suffix = "hits" if hit else "misses"
    try:
        r = redis_client if redis_client is not None else get_redis()
        pipe = r.pipeline()
        pipe.incr(f"cache:{suffix}:{team_id}")
        pipe.incr(f"cache:{suffix}:global")
        await pipe.execute()
    except Exception as exc:
        logger.warning("Failed to record cache metric in Valkey: %s", type(exc).__name__)


def schedule_cache_metric(team_id: str, hit: bool) -> None:
    _track_task(record_cache_metric(team_id=team_id, hit=hit))


async def get_cache_stats(
    team_id: Optional[str] = None,
    redis_client: Optional[Any] = None,
    db_pool: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return global (and optional per-team) Valkey hit rates + active Neon entry count."""
    global_hits = 0
    global_misses = 0
    team_hits: Optional[int] = None
    team_misses: Optional[int] = None

    try:
        r = redis_client if redis_client is not None else get_redis()
        keys = ["cache:hits:global", "cache:misses:global"]
        if team_id:
            keys.extend([f"cache:hits:{team_id}", f"cache:misses:{team_id}"])
        vals = await r.mget(*keys)
        global_hits = int(vals[0] or 0)
        global_misses = int(vals[1] or 0)
        if team_id:
            team_hits = int(vals[2] or 0)
            team_misses = int(vals[3] or 0)
    except Exception as exc:
        logger.warning("Failed reading cache stats from Valkey: %s", type(exc).__name__)

    active_entries = 0
    try:
        pool = db_pool if db_pool is not None else get_db_pool()
        async with pool.acquire() as conn:
            if team_id:
                active_entries = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM semantic_cache WHERE team_id = $1::uuid AND expires_at > NOW()",
                        team_id,
                    )
                    or 0
                )
            else:
                active_entries = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM semantic_cache WHERE expires_at > NOW()"
                    )
                    or 0
                )
    except Exception as exc:
        logger.warning("Failed reading cache entry count from Postgres: %s", type(exc).__name__)

    g_total = global_hits + global_misses
    result: Dict[str, Any] = {
        "global": {
            "hits": global_hits,
            "misses": global_misses,
            "hit_rate": round(global_hits / g_total, 4) if g_total > 0 else 0.0,
        },
        "active_entries": active_entries,
    }
    if team_id is not None and team_hits is not None and team_misses is not None:
        t_total = team_hits + team_misses
        result["team"] = {
            "team_id": team_id,
            "hits": team_hits,
            "misses": team_misses,
            "hit_rate": round(team_hits / t_total, 4) if t_total > 0 else 0.0,
        }
    return result
