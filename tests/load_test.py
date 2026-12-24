"""G2 Load Test: 50 Concurrent SSE Streams measuring pure gateway overhead.

Usage:
  Local controlled benchmark (isolates pure gateway overhead, excludes provider RTT):
    python tests/load_test.py --mode local-benchmark --concurrency 50 --requests 50

  Live deployed benchmark (reports total RTT and X-Tomato-Latency-Ms gateway handshake):
    python tests/load_test.py --mode live --base-url https://<render-url> --concurrency 50 --requests 50
"""

import argparse
import asyncio
from decimal import Decimal
from pathlib import Path
import sys
import time
from typing import Any, AsyncIterator, Dict, List, Optional

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import httpx
from fastapi import FastAPI

from packages.shared.config import Settings
from packages.shared.models import AuthenticatedKey
from services.gateway import circuit_breaker as cb_mod
from services.gateway import limits as limits_mod
from services.gateway import tracing as tracing_mod
from services.gateway.auth import get_authenticated_key
from services.gateway.providers.gemini import GeminiProvider
from services.gateway.providers.groq import GroqProvider
from services.gateway.routes import chat


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (pct / 100.0) * (len(ordered) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


class _BenchRedis:
    """Zero-network async stub mirroring Valkey pipeline semantics for local benchmarking."""

    def __init__(self) -> None:
        self.data: Dict[str, str] = {
            "budget:inr:bench-team": "0",
            "budget:tokens:bench-team": "0",
        }
        self.stream_count = 0

    async def get(self, key: str) -> Optional[str]:
        return self.data.get(key)

    async def mget(self, *keys: str) -> List[Optional[str]]:
        return [self.data.get(k) for k in keys]

    async def set(self, key: str, value: Any, ex: Optional[int] = None, nx: bool = False) -> bool:
        if nx and key in self.data:
            return False
        self.data[key] = str(value)
        return True

    async def incr(self, key: str, amount: int = 1) -> int:
        val = int(float(self.data.get(key, 0))) + int(amount)
        self.data[key] = str(val)
        return val

    async def expire(self, key: str, ttl: int) -> bool:
        return True

    async def delete(self, key: str) -> int:
        return 1 if self.data.pop(key, None) is not None else 0

    async def xadd(self, stream: str, fields: Dict[str, str], maxlen: Optional[int] = None, approximate: bool = True):
        self.stream_count += 1
        return f"{self.stream_count}-0"

    def pipeline(self):
        store = self

        class _Pipe:
            def __init__(self) -> None:
                self.ops: List[Any] = []

            def incr(self, k: str, a: int = 1):
                self.ops.append(("incr", k, a))
                return self

            def incrby(self, k: str, a: int):
                self.ops.append(("incr", k, a))
                return self

            def incrbyfloat(self, k: str, a: float):
                self.ops.append(("incrbyfloat", k, a))
                return self

            def expire(self, k: str, t: int):
                return self

            def set(self, k: str, v: Any, ex: Optional[int] = None, nx: bool = False):
                self.ops.append(("set", k, str(v), nx))
                return self

            def delete(self, k: str):
                self.ops.append(("delete", k))
                return self

            async def execute(self):
                out = []
                for op in self.ops:
                    kind = op[0]
                    if kind == "incr":
                        val = int(float(store.data.get(op[1], 0))) + int(op[2])
                        store.data[op[1]] = str(val)
                        out.append(val)
                    elif kind == "incrbyfloat":
                        val = float(store.data.get(op[1], 0.0)) + float(op[2])
                        store.data[op[1]] = str(val)
                        out.append(val)
                    elif kind == "set":
                        if op[3] and op[1] in store.data:
                            out.append(False)
                        else:
                            store.data[op[1]] = op[2]
                            out.append(True)
                    elif kind == "delete":
                        store.data.pop(op[1], None)
                        out.append(1)
                    else:
                        out.append(True)
                self.ops.clear()
                return out

        return _Pipe()


_SSE_CHUNKS = [
    b'data: {"id":"b1","choices":[{"index":0,"delta":{"content":"Tomato "}}]}\n\n',
    b'data: {"id":"b1","choices":[{"index":0,"delta":{"content":"AI "}}]}\n\n',
    b'data: {"id":"b1","choices":[{"index":0,"delta":{"content":"Platform "}}]}\n\n',
    b'data: {"id":"b1","choices":[{"index":0,"delta":{"content":"is "}}]}\n\n',
    b'data: {"id":"b1","choices":[{"index":0,"delta":{"content":"fast."}}]}\n\n',
    b'data: {"id":"b1","choices":[],"usage":{"prompt_tokens":12,"completion_tokens":5,"total_tokens":17}}\n\n',
    b"data: [DONE]\n\n",
]


class _StubSSEStream(httpx.AsyncByteStream):
    def __init__(self, delay_ms: float) -> None:
        self._delay_s = delay_ms / 1000.0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._delay_s > 0:
            await asyncio.sleep(self._delay_s)
        for chunk in _SSE_CHUNKS:
            yield chunk

    async def aclose(self) -> None:
        return None


async def run_local_benchmark(concurrency: int, total_requests: int, stub_delay_ms: float) -> None:
    bench_redis = _BenchRedis()
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_bench",
        gemini_api_key="AIza_bench",
        max_retries=0,
        cb_failure_threshold=50,
    )
    auth = AuthenticatedKey(
        api_key_id="bench-key",
        team_id="bench-team",
        team_name="benchmark",
        routing_policy="fastest",
        rpm_limit=100_000,
        budget_inr=Decimal("100000.0"),
        token_budget=1_000_000_000,
        blocked_topics=["forbidden_xyz"],
    )

    # Wire stub Redis for limits, CB & async trace XADD
    chat.get_settings = lambda: settings  # type: ignore[assignment]
    cb_mod.get_redis = lambda: bench_redis  # type: ignore[assignment]
    limits_mod.get_redis = lambda: bench_redis  # type: ignore[assignment]
    tracing_mod.get_redis = lambda: bench_redis  # type: ignore[assignment]

    def _no_db():
        raise RuntimeError("benchmark uses in-memory budget cache")

    limits_mod.get_db_pool = _no_db  # type: ignore[assignment]

    def _mock_upstream(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_StubSSEStream(stub_delay_ms),
        )

    app = FastAPI()
    app.state.http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(_mock_upstream),
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=100),
    )
    app.state.providers = {
        "groq": GroqProvider(api_key="gsk_bench"),
        "gemini": GeminiProvider(api_key="AIza_bench"),
    }
    app.dependency_overrides[get_authenticated_key] = lambda: auth
    app.include_router(chat.router)

    sem = asyncio.Semaphore(concurrency)
    overhead_ms: List[float] = []
    handshake_ms: List[float] = []
    successes = 0
    errors = 0

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://bench.local",
        timeout=30.0,
    ) as client:
        # Single warmup request to initialize FastAPI routing & regex caches
        await client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_bench"},
            json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "warmup"}]},
        )

        async def _worker() -> None:
            nonlocal successes, errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    async with client.stream(
                        "POST",
                        "/v1/chat/completions",
                        headers={"Authorization": "Bearer tm_bench"},
                        json={
                            "model": "auto",
                            "stream": True,
                            "messages": [{"role": "user", "content": "My phone is 9876543210, say hello."}],
                        },
                    ) as resp:
                        body = await resp.aread()
                        total_ms = (time.perf_counter() - t0) * 1000.0
                        if resp.status_code == 200 and b"data: [DONE]" in body:
                            successes += 1
                            overhead_ms.append(max(0.0, total_ms - stub_delay_ms))
                            hdr = resp.headers.get("x-tomato-latency-ms")
                            if hdr is not None:
                                handshake_ms.append(float(hdr))
                        else:
                            errors += 1
                except Exception:
                    errors += 1

        wall_start = time.perf_counter()
        await asyncio.gather(*[_worker() for _ in range(total_requests)])
        wall_s = max(0.001, time.perf_counter() - wall_start)
        await asyncio.sleep(0.05)  # allow fire-and-forget XADD tasks to complete

    await app.state.http_client.aclose()
    _print_report(
        mode="local-benchmark",
        concurrency=concurrency,
        total_requests=total_requests,
        successes=successes,
        errors=errors,
        overhead_ms=overhead_ms,
        handshake_ms=handshake_ms,
        wall_s=wall_s,
    )


async def run_live_benchmark(
    base_url: str,
    api_key: Optional[str],
    concurrency: int,
    total_requests: int,
) -> None:
    base = base_url.rstrip("/")
    async with httpx.AsyncClient(timeout=60.0) as client:
        key = api_key
        if not key:
            r = await client.post(
                f"{base}/api/eval/team",
                json={"rpm": max(120, total_requests * 2), "budget_inr": 50.0},
            )
            r.raise_for_status()
            key = r.json()["api_key"]

        sem = asyncio.Semaphore(concurrency)
        total_rtts: List[float] = []
        handshake_ms: List[float] = []
        successes = 0
        errors = 0

        async def _worker() -> None:
            nonlocal successes, errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    async with client.stream(
                        "POST",
                        f"{base}/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": "auto",
                            "stream": True,
                            "max_tokens": 32,
                            "messages": [{"role": "user", "content": "Reply with OK"}],
                        },
                    ) as resp:
                        body = await resp.aread()
                        rtt = (time.perf_counter() - t0) * 1000.0
                        if resp.status_code == 200 and b"data: [DONE]" in body:
                            successes += 1
                            total_rtts.append(rtt)
                            hdr = resp.headers.get("x-tomato-latency-ms")
                            if hdr is not None:
                                handshake_ms.append(float(hdr))
                        else:
                            errors += 1
                except Exception:
                    errors += 1

        wall_start = time.perf_counter()
        await asyncio.gather(*[_worker() for _ in range(total_requests)])
        wall_s = max(0.001, time.perf_counter() - wall_start)

    _print_report(
        mode="live",
        concurrency=concurrency,
        total_requests=total_requests,
        successes=successes,
        errors=errors,
        overhead_ms=handshake_ms if handshake_ms else total_rtts,
        handshake_ms=total_rtts,
        wall_s=wall_s,
        live_labels=True,
    )


def _print_report(
    mode: str,
    concurrency: int,
    total_requests: int,
    successes: int,
    errors: int,
    overhead_ms: List[float],
    handshake_ms: List[float],
    wall_s: float,
    live_labels: bool = False,
) -> None:
    success_rate = (successes / total_requests * 100.0) if total_requests else 0.0
    gw_values = handshake_ms if handshake_ms else overhead_ms
    gw_p50 = _percentile(gw_values, 50)
    gw_p95 = _percentile(gw_values, 95)
    gw_p99 = _percentile(gw_values, 99)
    e2e_p50 = _percentile(overhead_ms, 50)
    e2e_p95 = _percentile(overhead_ms, 95)
    rps = total_requests / wall_s
    target_met = "PASS (< 50 ms)" if gw_p95 < 50.0 else "ABOVE TARGET"

    print("\n### G2 Load Test Summary\n")
    print("| Metric | Value |")
    print("|---|---|")
    print(f"| Mode | `{mode}` |")
    print(f"| Concurrency | {concurrency} |")
    print(f"| Requests | {total_requests} |")
    print(f"| Success Rate | {success_rate:.1f}% ({successes}/{total_requests}, {errors} errors) |")
    print(f"| p50 Gateway Overhead (`X-Tomato-Latency-Ms`) | {gw_p50:.2f} ms |")
    print(f"| p95 Gateway Overhead (`X-Tomato-Latency-Ms`) | {gw_p95:.2f} ms ({target_met}) |")
    print(f"| p99 Gateway Overhead (`X-Tomato-Latency-Ms`) | {gw_p99:.2f} ms |")
    extra_label = "p50 / p95 End-to-End RTT" if live_labels else "p50 / p95 Total Client Drain (incl. in-process ASGI buffer)"
    print(f"| {extra_label} | {e2e_p50:.2f} / {e2e_p95:.2f} ms |")
    print(f"| Throughput | {rps:.1f} req/s (wall: {wall_s:.3f} s) |")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato AI Platform G2 SSE Load Test")
    parser.add_argument("--mode", choices=["local-benchmark", "live"], default="local-benchmark")
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--requests", type=int, default=50)
    parser.add_argument("--stub-delay-ms", type=float, default=20.0)
    parser.add_argument("--base-url", type=str, default="http://localhost:8000")
    parser.add_argument("--api-key", type=str, default=None)
    args = parser.parse_args()

    if args.mode == "local-benchmark":
        asyncio.run(run_local_benchmark(args.concurrency, args.requests, args.stub_delay_ms))
    else:
        asyncio.run(run_live_benchmark(args.base_url, args.api_key, args.concurrency, args.requests))


if __name__ == "__main__":
    main()
