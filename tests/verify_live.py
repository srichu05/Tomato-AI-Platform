"""Automated live deployment grading contract verifier.

Usage:
  python tests/verify_live.py --base-url https://<your-render-service>.onrender.com
"""

import argparse
import asyncio
import os
import sys
from typing import List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx

# Verified Verhoeff-valid 12-digit Aadhaar test sample (never a real citizen ID)
_VALID_AADHAAR = "2345 6789 0124"
_DEVANAGARI_PHONE = "९८७६५४३२१०"


def _record(results: List[Tuple[str, bool, str]], name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    badge = "PASS" if ok else "FAIL"
    print(f"[{badge}] {name}: {detail}")


def _resolve_admin_key(explicit: Optional[str], base_url: str) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    env_key = os.environ.get("ADMIN_API_KEY", "").strip()
    if env_key:
        return env_key
    host = (urlparse(base_url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1"):
        try:
            from dotenv import dotenv_values

            vals = dotenv_values(".env")
            local_key = (vals.get("ADMIN_API_KEY") or "").strip()
            if local_key:
                return local_key
        except Exception:
            pass
    return ""


async def _cleanup_eval_teams(
    client: httpx.AsyncClient,
    minted_prefixes: Set[str],
    admin_key: str,
) -> None:
    if not minted_prefixes:
        return
    if not admin_key:
        print("\n[WARN] --cleanup skipped: set --admin-key or ADMIN_API_KEY.")
        return

    # Give the in-process Valkey trace worker a brief window to flush pending
    # trace rows before deleting the temporary eval teams.
    await asyncio.sleep(3.0)
    headers = {"X-Admin-Key": admin_key}
    removed = 0
    try:
        r_teams = await client.get("/api/teams")
        if r_teams.status_code != 200:
            print(f"\n[WARN] Cleanup could not list teams (HTTP {r_teams.status_code}).")
            return
        for team in r_teams.json().get("teams", []):
            name = str(team.get("name", ""))
            tid = str(team.get("id", ""))
            if not name.startswith("eval-team-") or not tid:
                continue
            r_keys = await client.get(f"/api/teams/{tid}/keys")
            if r_keys.status_code != 200:
                continue
            prefixes = {str(k.get("key_prefix", "")) for k in r_keys.json().get("keys", [])}
            if prefixes & minted_prefixes:
                r_del = await client.delete(f"/api/teams/{tid}", headers=headers)
                if r_del.status_code == 200:
                    removed += 1
                    print(f"[CLEANUP] Deleted temporary team {name} ({tid[:8]}...)")
                else:
                    print(f"[WARN] Failed deleting {name} (HTTP {r_del.status_code}).")
        print(f"[CLEANUP] Removed {removed}/{len(minted_prefixes)} temporary eval team(s).")
    except Exception as exc:
        print(f"\n[WARN] Cleanup failed: {type(exc).__name__}")


async def verify_live(
    base_url: str,
    cleanup: bool = False,
    admin_key: Optional[str] = None,
) -> int:
    base = base_url.rstrip("/")
    results: List[Tuple[str, bool, str]] = []
    minted_prefixes: Set[str] = set()

    async with httpx.AsyncClient(base_url=base, timeout=45.0) as client:
        # 1. Health check (Neon SELECT 1 + Valkey PING)
        try:
            r = await client.get("/health")
            data = r.json()
            ok = r.status_code == 200 and data.get("postgres") == "ok" and data.get("redis") == "ok"
            _record(results, "1. GET /health", ok, f"status={r.status_code}, pg={data.get('postgres')}, redis={data.get('redis')}")
        except Exception as exc:
            _record(results, "1. GET /health", False, type(exc).__name__)

        # 2. Eval providers hook
        providers = []
        try:
            r = await client.get("/api/eval/providers")
            data = r.json()
            providers = data.get("providers", [])
            ok = r.status_code == 200 and set(providers) == {"groq", "gemini"}
            _record(results, "2. GET /api/eval/providers", ok, f"providers={providers}")
        except Exception as exc:
            _record(results, "2. GET /api/eval/providers", False, type(exc).__name__)

        # 3. Eval team creation hook (rpm=5, budget_inr=10, blocked_topics=["cryptocurrency"])
        api_key = ""
        try:
            r = await client.post(
                "/api/eval/team",
                json={"rpm": 5, "budget_inr": 10.0, "blocked_topics": ["cryptocurrency"]},
            )
            data = r.json()
            api_key = data.get("api_key", "")
            ok = r.status_code == 200 and api_key.startswith("tm_")
            if ok:
                minted_prefixes.add(api_key[:11])
            _record(results, "3. POST /api/eval/team", ok, f"status={r.status_code}, prefix={api_key[:7]}...")
        except Exception as exc:
            _record(results, "3. POST /api/eval/team", False, type(exc).__name__)

        if not api_key:
            print("\nAborting remaining checks because no API key was issued.")
            return 1

        auth_hdr = {"Authorization": f"Bearer {api_key}"}

        # 4a. Non-streaming auto routing + tools passthrough
        primary_provider = ""
        try:
            r = await client.post(
                "/v1/chat/completions",
                headers=auth_hdr,
                json={
                    "model": "auto",
                    "max_tokens": 64,
                    "messages": [{"role": "user", "content": "What is 2+2? Reply concisely."}],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "get_time",
                                "description": "Get current UTC time",
                                "parameters": {"type": "object", "properties": {}},
                            },
                        }
                    ],
                },
            )
            primary_provider = r.headers.get("x-tomato-provider", "")
            ok = r.status_code == 200 and bool(primary_provider)
            _record(
                results,
                "4a. /v1/chat/completions (auto + tools)",
                ok,
                f"status={r.status_code}, provider={primary_provider}, model={r.headers.get('x-tomato-model')}",
            )
        except Exception as exc:
            _record(results, "4a. /v1/chat/completions (auto + tools)", False, type(exc).__name__)

        # 4b. SSE Streaming headers + [DONE]
        try:
            async with client.stream(
                "POST",
                "/v1/chat/completions",
                headers=auth_hdr,
                json={
                    "model": "auto",
                    "stream": True,
                    "max_tokens": 32,
                    "messages": [{"role": "user", "content": "Say hello"}],
                },
            ) as rs:
                body = await rs.aread()
                ok = (
                    rs.status_code == 200
                    and rs.headers.get("content-type", "").startswith("text/event-stream")
                    and rs.headers.get("cache-control") == "no-cache"
                    and rs.headers.get("x-accel-buffering") == "no"
                    and b"data: [DONE]" in body
                )
                _record(
                    results,
                    "4b. /v1/chat/completions (SSE stream)",
                    ok,
                    f"status={rs.status_code}, cc={rs.headers.get('cache-control')}, xab={rs.headers.get('x-accel-buffering')}, bytes={len(body)}",
                )
        except Exception as exc:
            _record(results, "4b. /v1/chat/completions (SSE stream)", False, type(exc).__name__)

        # 5. Chaos header injection (target primary winner so real failover + CB isolation are tested)
        try:
            chaos_target = primary_provider or (providers[0] if providers else "groq")
            rc = await client.post(
                "/v1/chat/completions",
                headers={**auth_hdr, "X-Tomato-Chaos": f"fail-provider={chaos_target}"},
                json={"model": "auto", "max_tokens": 32, "messages": [{"role": "user", "content": "Reply OK"}]},
            )
            rcb = await client.get("/api/circuit-breakers")
            cb_state = rcb.json().get("providers", {}).get(chaos_target, {}).get("state")
            ok = (
                rc.status_code == 200
                and rc.headers.get("x-tomato-provider") != chaos_target
                and rc.headers.get("x-tomato-fallback") == "true"
                and cb_state == "closed"
            )
            _record(
                results,
                "5. X-Tomato-Chaos fallback + CB isolation",
                ok,
                f"status={rc.status_code}, winner={rc.headers.get('x-tomato-provider')}, fallback={rc.headers.get('x-tomato-fallback')}, cb_{chaos_target}={cb_state}",
            )
        except Exception as exc:
            _record(results, "5. X-Tomato-Chaos fallback + CB isolation", False, type(exc).__name__)

        # 6a. PII + Hindi redaction
        try:
            rp = await client.post(
                "/v1/chat/completions",
                headers=auth_hdr,
                json={
                    "model": "auto",
                    "max_tokens": 32,
                    "messages": [
                        {
                            "role": "user",
                            "content": f"Phone 9876543210, Aadhaar {_VALID_AADHAAR}, मेरा नंबर {_DEVANAGARI_PHONE}. Say OK.",
                        }
                    ],
                },
            )
            ok = rp.status_code == 200 and rp.headers.get("x-tomato-pii-redacted") == "true"
            _record(results, "6a. PII + Hindi redaction", ok, f"status={rp.status_code}, pii_redacted={rp.headers.get('x-tomato-pii-redacted')}")
        except Exception as exc:
            _record(results, "6a. PII + Hindi redaction", False, type(exc).__name__)

        # 6b. Blocked topic rejection (consumes RPM slot 5)
        try:
            rb = await client.post(
                "/v1/chat/completions",
                headers=auth_hdr,
                json={"model": "auto", "messages": [{"role": "user", "content": "Give me cryptocurrency tips"}]},
            )
            ok = rb.status_code == 400
            _record(results, "6b. Blocked topic policy (400)", ok, f"status={rb.status_code}")
        except Exception as exc:
            _record(results, "6b. Blocked topic policy (400)", False, type(exc).__name__)

        # 6c. RPM rate limit enforcement (429 after rpm=5)
        try:
            rr = await client.post(
                "/v1/chat/completions",
                headers=auth_hdr,
                json={"model": "auto", "messages": [{"role": "user", "content": "Should hit 429"}]},
            )
            ok = rr.status_code == 429
            _record(results, "6c. RPM limit enforcement (429)", ok, f"status={rr.status_code}, retry_after={rr.headers.get('retry-after')}")
        except Exception as exc:
            _record(results, "6c. RPM limit enforcement (429)", False, type(exc).__name__)

        # 7. Semantic cache MISS -> HIT (separate eval key so RPM is fresh)
        try:
            rk2 = await client.post("/api/eval/team", json={"rpm": 20, "budget_inr": 10.0})
            k2_raw = rk2.json()["api_key"]
            minted_prefixes.add(k2_raw[:11])
            k2_hdr = {"Authorization": f"Bearer {k2_raw}"}
            cache_prompt = "In one sentence, what does a food delivery app do? [verify-live-cache]"
            c1 = await client.post(
                "/v1/chat/completions",
                headers=k2_hdr,
                json={"model": "auto", "temperature": 0.0, "max_tokens": 48, "messages": [{"role": "user", "content": cache_prompt}]},
            )
            c2 = None
            for _ in range(3):
                await asyncio.sleep(2.0)
                c2 = await client.post(
                    "/v1/chat/completions",
                    headers=k2_hdr,
                    json={"model": "auto", "temperature": 0.0, "max_tokens": 48, "messages": [{"role": "user", "content": cache_prompt}]},
                )
                if c2.status_code == 200 and c2.headers.get("x-tomato-cache") == "HIT":
                    break
            ok = (
                c1.status_code == 200
                and c1.headers.get("x-tomato-cache") == "MISS"
                and c2 is not None
                and c2.status_code == 200
                and c2.headers.get("x-tomato-cache") == "HIT"
                and c2.headers.get("x-tomato-cost-inr") == "0.000000"
            )
            _record(
                results,
                "7. Semantic cache MISS -> HIT",
                ok,
                f"c1={c1.headers.get('x-tomato-cache')}, c2={c2.headers.get('x-tomato-cache') if c2 else 'none'}, sim={c2.headers.get('x-tomato-cache-similarity') if c2 else 'none'}, cost={c2.headers.get('x-tomato-cost-inr') if c2 else 'none'}",
            )
        except Exception as exc:
            _record(results, "7. Semantic cache MISS -> HIT", False, type(exc).__name__)

        # 8. Observability, Prompts & Mock Orders
        for idx, path in enumerate(["/api/metrics/overview", "/api/traces", "/api/prompts", "/api/orders"], start=1):
            try:
                ro = await client.get(path)
                _record(results, f"8{chr(96 + idx)}. GET {path}", ro.status_code == 200, f"status={ro.status_code}")
            except Exception as exc:
                _record(results, f"8{chr(96 + idx)}. GET {path}", False, type(exc).__name__)

        if cleanup:
            resolved_key = _resolve_admin_key(admin_key, base)
            await _cleanup_eval_teams(client, minted_prefixes, resolved_key)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nContract verification complete: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify Tomato AI Platform live deployment contract")
    parser.add_argument("--base-url", required=True, help="Deployed gateway URL, e.g. https://tomato-ai-gateway.onrender.com")
    parser.add_argument("--cleanup", action="store_true", help="Delete temporary eval-team-* records created by this run")
    parser.add_argument("--admin-key", default=None, help="Admin API key for --cleanup (defaults to ADMIN_API_KEY env var)")
    args = parser.parse_args()
    sys.exit(asyncio.run(verify_live(args.base_url, cleanup=args.cleanup, admin_key=args.admin_key)))


if __name__ == "__main__":
    main()
