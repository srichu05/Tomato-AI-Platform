"""Background prompt/model comparison eval runner (M6)."""

from decimal import Decimal
import json
import logging
import re
import time
from typing import Any, Callable, Coroutine, Dict, List, Optional, Tuple

import httpx

from packages.shared.config import Settings
from packages.shared.db import get_db_pool
from packages.shared.pricing import calculate_cost_inr
from services.gateway.guardrails import redact_messages
from services.gateway.limits import extract_usage
from services.gateway.providers.base import BaseProviderAdapter, ProviderError
from services.gateway.routing import resolve_candidates

logger = logging.getLogger(__name__)

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def extract_variables(template: str) -> List[str]:
    """Extract deduplicated {{variable}} placeholders preserving appearance order."""
    return list(dict.fromkeys(_VAR_RE.findall(template or "")))


def render_template(template: str, variables: Dict[str, Any]) -> str:
    """Safely substitute {{key}} placeholders without interpreting arbitrary expressions."""
    def _sub(match: re.Match) -> str:
        name = match.group(1)
        return str(variables[name]) if name in variables else match.group(0)

    return _VAR_RE.sub(_sub, template or "")


def score_eval_item(output: str, item: Dict[str, Any]) -> Tuple[float, Dict[str, Any]]:
    """Deterministic scoring supporting exact match, keyword coverage, and JSON keys."""
    text = (output or "").strip()
    lower = text.lower()

    if "expected_exact" in item and item["expected_exact"] is not None:
        expected = str(item["expected_exact"]).strip().lower()
        score = 1.0 if lower == expected else 0.0
        return score, {"mode": "exact", "passed": score == 1.0}

    expected_json_keys = item.get("expected_json_keys")
    if isinstance(expected_json_keys, list) and expected_json_keys:
        try:
            cleaned = text
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                present = [k for k in expected_json_keys if k in parsed]
                score = len(present) / len(expected_json_keys)
                return round(score, 4), {"mode": "json_keys", "matched": present, "expected": expected_json_keys}
        except Exception:
            return 0.0, {"mode": "json_keys", "error": "invalid_json"}
        return 0.0, {"mode": "json_keys", "error": "not_object"}

    keywords = item.get("expected_keywords")
    if isinstance(keywords, list) and keywords:
        matched = [kw for kw in keywords if str(kw).strip().lower() in lower]
        score = len(matched) / len(keywords)
        return round(score, 4), {"mode": "keywords", "matched": matched, "expected": keywords}

    # Default non-empty check if no explicit grader configured
    return (1.0 if text else 0.0), {"mode": "non_empty"}


def _percentile(values: List[int], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    idx = max(0, min(len(ordered) - 1, idx))
    return float(ordered[idx])


async def run_eval_job(
    run_id: str,
    prompt_id: str,
    dataset_id: str,
    version_ids: List[str],
    models: List[str],
    http_client: httpx.AsyncClient,
    providers: Dict[str, BaseProviderAdapter],
    settings: Settings,
    db_pool: Optional[Any] = None,
    llm_caller: Optional[
        Callable[[str, List[Dict[str, Any]]], Coroutine[Any, Any, Tuple[Dict[str, Any], str]]]
    ] = None,
) -> Dict[str, Any]:
    """Execute (version x model x dataset_item) matrix and persist results in eval_runs."""
    pool = db_pool if db_pool is not None else get_db_pool()
    try:
        async with pool.acquire() as conn:
            ver_rows = await conn.fetch(
                """
                SELECT id::text, version, template
                FROM prompt_versions
                WHERE prompt_id = $1::uuid AND id = ANY($2::uuid[])
                ORDER BY version ASC
                """,
                prompt_id,
                version_ids,
            )
            dataset_row = await conn.fetchrow(
                "SELECT id::text, name, items FROM eval_datasets WHERE id = $1::uuid",
                dataset_id,
            )

        if not ver_rows or dataset_row is None:
            raise RuntimeError("Selected prompt versions or eval dataset not found.")

        raw_items = dataset_row["items"]
        items = json.loads(raw_items) if isinstance(raw_items, str) else list(raw_items or [])
        matrix: List[Dict[str, Any]] = []

        for ver in ver_rows:
            ver_id = ver["id"]
            ver_num = int(ver["version"])
            template = str(ver["template"])

            for model_name in models:
                scores: List[float] = []
                latencies: List[int] = []
                total_tokens = 0
                total_cost = Decimal("0")
                samples: List[Dict[str, Any]] = []
                provider_used = ""

                for item in items:
                    variables = item.get("variables") or {}
                    sys_prompt = render_template(template, variables)
                    user_input = str(item.get("input") or "")
                    messages = [
                        {"role": "system", "content": sys_prompt},
                        {
                            "role": "user",
                            "content": f"{user_input}\n\nRespond in plain text only (no tool calls).",
                        },
                    ]
                    sanitized, _, _ = redact_messages(messages)

                    start = time.perf_counter()
                    output_text = ""
                    err_msg: Optional[str] = None
                    try:
                        if llm_caller is not None:
                            data, provider_used = await llm_caller(model_name, sanitized)
                            actual_model = model_name
                        else:
                            candidates = resolve_candidates(
                                model_requested=model_name,
                                routing_policy="cheapest",
                                active_providers=settings.active_providers(),
                                providers=providers,
                                settings=settings,
                            )
                            if not candidates:
                                raise RuntimeError("No configured providers available for eval.")
                            target = candidates[0]
                            adapter = providers[target.provider]
                            provider_used = target.provider
                            actual_model = target.model
                            data, _ = await adapter.chat_completion(
                                client=http_client,
                                payload={
                                    "model": actual_model,
                                    "messages": sanitized,
                                    "temperature": 0.0,
                                    "max_tokens": 256,
                                },
                                timeout=settings.request_timeout_seconds,
                            )

                        choices = data.get("choices") or []
                        if choices:
                            output_text = str((choices[0].get("message") or {}).get("content") or "")
                        p_tok, c_tok, t_tok = extract_usage(data)
                        total_tokens += t_tok
                        total_cost += calculate_cost_inr(actual_model, p_tok, c_tok)
                    except (ProviderError, Exception) as exc:
                        err_msg = type(exc).__name__

                    latency_ms = int((time.perf_counter() - start) * 1000)
                    latencies.append(latency_ms)

                    if err_msg is not None:
                        item_score = 0.0
                        detail: Dict[str, Any] = {"error": err_msg}
                    else:
                        item_score, detail = score_eval_item(output_text, item)
                    scores.append(item_score)
                    samples.append(
                        {
                            "item_id": item.get("id"),
                            "score": item_score,
                            "latency_ms": latency_ms,
                            "detail": detail,
                            "output_preview": output_text[:200],
                        }
                    )

                count = len(items)
                avg_acc = round(sum(scores) / count, 4) if count > 0 else 0.0
                avg_lat = round(sum(latencies) / count, 2) if count > 0 else 0.0
                passed = sum(1 for s in scores if s >= 0.999)

                matrix.append(
                    {
                        "version_id": ver_id,
                        "version": ver_num,
                        "model": model_name,
                        "provider": provider_used,
                        "accuracy": avg_acc,
                        "passed": passed,
                        "total": count,
                        "avg_latency_ms": avg_lat,
                        "p95_latency_ms": round(_percentile(latencies, 95), 2),
                        "total_tokens": total_tokens,
                        "total_cost_inr": float(total_cost.quantize(Decimal("0.000001"))),
                        "samples": samples,
                    }
                )

        results = {
            "dataset_name": dataset_row["name"],
            "matrix": matrix,
        }
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE eval_runs
                SET status = 'completed', results = $2::jsonb
                WHERE id = $1::uuid
                """,
                run_id,
                json.dumps(results),
            )
        return results
    except Exception as exc:
        logger.warning("Eval run %s failed: %s", run_id, type(exc).__name__)
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE eval_runs
                SET status = 'failed', results = $2::jsonb
                WHERE id = $1::uuid
                """,
                run_id,
                json.dumps({"error": f"Eval run failed: {type(exc).__name__}"}),
            )
        return {"error": type(exc).__name__}
