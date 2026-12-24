"""Phase 3 deterministic unit & contract tests (M4 cache, M7 tracing/worker/observability, G3 shadow)."""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

import httpx
import pytest
import respx
from fastapi import FastAPI

from packages.shared.config import Settings
from packages.shared.models import AuthenticatedKey, ChatCompletionRequest
from services.gateway import circuit_breaker as cb_mod
from services.gateway import limits as limits_mod
from services.gateway import semantic_cache as cache_mod
from services.gateway import shadow as shadow_mod
from services.gateway import tracing as tracing_mod
from services.gateway.auth import get_authenticated_key
from services.gateway.providers.gemini import GeminiProvider
from services.gateway.providers.groq import GroqProvider
from services.gateway.routes import chat, observability
from services.worker import main as worker_mod


def _make_settings(**overrides: Any) -> Settings:
    defaults: Dict[str, Any] = dict(
        _env_file=None,
        groq_api_key="gsk_test",
        gemini_api_key="AIza_test",
        semantic_cache_enabled=True,
        semantic_cache_threshold=0.94,
        semantic_cache_ttl_seconds=3600,
        max_retries=0,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _make_auth(**overrides: Any) -> AuthenticatedKey:
    defaults: Dict[str, Any] = dict(
        api_key_id="00000000-0000-0000-0000-000000000011",
        team_id="00000000-0000-0000-0000-000000000022",
        team_name="alpha",
        routing_policy="cheapest",
        rpm_limit=60,
        budget_inr=Decimal("100.0"),
        token_budget=1_000_000,
        blocked_topics=[],
    )
    defaults.update(overrides)
    return AuthenticatedKey(**defaults)


class FakeRedis:
    def __init__(self) -> None:
        self.data: Dict[str, str] = {}
        self.stream: List[tuple] = []
        self.acked: List[str] = []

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

    async def xadd(self, stream: str, fields: Dict[str, str], maxlen: Optional[int] = None, approximate: bool = True):
        msg_id = f"{len(self.stream) + 1}-0"
        self.stream.append((msg_id, fields))
        return msg_id

    async def xgroup_create(self, name: str, groupname: str, id: str = "0", mkstream: bool = True):
        raise RuntimeError("BUSYGROUP Consumer Group name already exists")

    async def xreadgroup(self, groupname: str, consumername: str, streams: Dict[str, str], count: int = 50, block: int = 5000):
        if not self.stream:
            return []
        batch = self.stream[:count]
        self.stream = self.stream[count:]
        return [(list(streams.keys())[0], batch)]

    async def xack(self, stream: str, group: str, *ids: str):
        self.acked.extend(ids)
        return len(ids)

    def pipeline(self):
        store = self

        class _Pipe:
            def __init__(self):
                self.ops = []

            def incr(self, k, a=1):
                self.ops.append(("incr", k, a))
                return self

            def incrby(self, k, a):
                self.ops.append(("incr", k, a))
                return self

            def incrbyfloat(self, k, a):
                self.ops.append(("incrbyfloat", k, a))
                return self

            def expire(self, k, t):
                self.ops.append(("expire", k, t))
                return self

            def set(self, k, v, ex=None, nx=False):
                self.ops.append(("set", k, str(v), nx))
                return self

            def delete(self, k):
                self.ops.append(("delete", k))
                return self

            async def execute(self):
                res = []
                for op in self.ops:
                    if op[0] == "incr":
                        val = int(float(store.data.get(op[1], 0))) + int(op[2])
                        store.data[op[1]] = str(val)
                        res.append(val)
                    elif op[0] == "incrbyfloat":
                        val = float(store.data.get(op[1], 0.0)) + float(op[2])
                        store.data[op[1]] = str(val)
                        res.append(val)
                    elif op[0] == "set":
                        if op[3] and op[1] in store.data:
                            res.append(False)
                        else:
                            store.data[op[1]] = op[2]
                            res.append(True)
                    elif op[0] == "delete":
                        store.data.pop(op[1], None)
                        res.append(1)
                    else:
                        res.append(True)
                self.ops.clear()
                return res

        return _Pipe()


# --- M4 Semantic Cache ---

def test_cache_bypass_rules():
    cfg = _make_settings()
    base = [{"role": "user", "content": "hi"}]

    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base, temperature=0.0), set(), None, cfg) is False
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base, temperature=0.5), set(), None, cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base, stream=True), set(), None, cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base, tools=[{"type": "function", "function": {"name": "x"}}]), set(), None, cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=[{"role": "tool", "content": "{}"}]), set(), None, cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base), {"groq"}, None, cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base), set(), "bypass", cfg) is True
    assert cache_mod.should_bypass_cache(ChatCompletionRequest(model="auto", messages=base, response_format={"type": "json_schema"}), set(), None, cfg) is True


def test_system_prompt_hash_isolation():
    h1 = cache_mod.compute_system_prompt_hash([{"role": "system", "content": "Be brief"}, {"role": "user", "content": "hi"}])
    h2 = cache_mod.compute_system_prompt_hash([{"role": "system", "content": "Be detailed"}, {"role": "user", "content": "hi"}])
    h3 = cache_mod.compute_system_prompt_hash([{"role": "user", "content": "hi"}])
    assert h1 != h2
    assert h3 == "none"


@pytest.mark.asyncio
@respx.mock
async def test_semantic_cache_hit_miss_and_trace_emission(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    cfg = _make_settings()
    enqueued: List[tracing_mod.TraceEvent] = []
    stored: List[Dict[str, Any]] = []

    monkeypatch.setattr(chat, "get_settings", lambda: cfg)
    monkeypatch.setattr(cb_mod, "get_redis", lambda: r)
    monkeypatch.setattr(limits_mod, "get_redis", lambda: r)
    monkeypatch.setattr(cache_mod, "get_redis", lambda: r)
    monkeypatch.setattr(limits_mod, "get_db_pool", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(chat, "enqueue_trace_event", lambda event, **kw: enqueued.append(event))

    async def fake_embed(client, text, settings):
        return [0.01] * 768

    async def fake_lookup(team_id, system_prompt_hash, embedding, threshold, db_pool=None):
        for item in stored:
            if item["team_id"] == team_id and item["sys_hash"] == system_prompt_hash:
                return cache_mod.CacheHit(
                    response_json=item["response_json"],
                    model_used=item["model_used"],
                    provider_used=item["provider_used"],
                    similarity=0.99,
                )
        return None

    def fake_store(team_id, system_prompt_hash, prompt_text, embedding, response_json, model_used, provider_used, ttl_seconds):
        stored.append({
            "team_id": team_id,
            "sys_hash": system_prompt_hash,
            "response_json": response_json,
            "model_used": model_used,
            "provider_used": provider_used,
        })

    monkeypatch.setattr(chat, "fetch_embedding", fake_embed)
    monkeypatch.setattr(chat, "lookup_cache", fake_lookup)
    monkeypatch.setattr(chat, "schedule_cache_store", fake_store)

    llm_route = respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "g1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Tomato delivers in 30m"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )
    )

    app = FastAPI()
    app.state.http_client = httpx.AsyncClient()
    app.state.providers = {"gemini": GeminiProvider(api_key="AIza_test"), "groq": GroqProvider(api_key="gsk_test")}
    app.dependency_overrides[get_authenticated_key] = lambda: _make_auth()
    app.include_router(chat.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r1 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_a"}, json={"model": "auto", "temperature": 0, "messages": [{"role": "user", "content": "Delivery time?"}]})
        r2 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_a"}, json={"model": "auto", "temperature": 0, "messages": [{"role": "user", "content": "How fast do you deliver?"}]})

        # Different team must MISS (tenant isolation)
        app.dependency_overrides[get_authenticated_key] = lambda: _make_auth(team_id="00000000-0000-0000-0000-000000000099")
        r3 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_b"}, json={"model": "auto", "temperature": 0, "messages": [{"role": "user", "content": "Delivery time?"}]})

    await asyncio.sleep(0.05)  # allow cache metric tasks to finish
    assert r1.status_code == 200 and r1.headers["x-tomato-cache"] == "MISS"
    assert r2.status_code == 200 and r2.headers["x-tomato-cache"] == "HIT"
    assert r2.headers["x-tomato-cost-inr"] == "0.000000"
    assert r3.status_code == 200 and r3.headers["x-tomato-cache"] == "MISS"
    assert len(llm_route.calls) == 2
    assert any(e.cache_hit is True and e.cost_inr == Decimal("0") for e in enqueued)
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_embedding_failure_fails_open(monkeypatch: pytest.MonkeyPatch):
    cfg = _make_settings()
    async with httpx.AsyncClient() as client:
        with respx.mock:
            respx.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent").mock(
                return_value=httpx.Response(500, text="boom")
            )
            emb = await cache_mod.fetch_embedding(client, "hello", cfg)
    assert emb is None


# --- M7 Worker ---

@pytest.mark.asyncio
async def test_worker_handles_busygroup_and_drains_with_xack():
    r = FakeRedis()
    await worker_mod.ensure_consumer_group(r, "tomato:traces")  # must ignore BUSYGROUP

    event = tracing_mod.TraceEvent(
        team_id="00000000-0000-0000-0000-000000000022",
        api_key_id="00000000-0000-0000-0000-000000000011",
        route="cheapest",
        model_requested="auto",
        model_used="gemini-3.5-flash-lite",
        provider="gemini",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        cost_inr=Decimal("0.000252"),
        latency_ms=120,
        status_code=200,
    )
    await r.xadd("tomato:traces", event.to_stream_fields())

    inserted: List[Any] = []

    class _FakeConn:
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def transaction(self):
            return self._Tx()

        async def executemany(self, sql, rows):
            inserted.extend(rows)

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    count = await worker_mod.drain_batch(r, _FakePool(), "tomato:traces", "test-consumer", block_ms=1)
    assert count == 1
    assert len(inserted) == 1
    assert r.acked == ["1-0"]


# --- G3 Shadow Traffic ---

@pytest.mark.asyncio
@respx.mock
async def test_shadow_traffic_non_blocking_and_emits_shadow_trace(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    cfg = _make_settings()
    enqueued: List[tracing_mod.TraceEvent] = []

    monkeypatch.setattr(chat, "get_settings", lambda: cfg)
    monkeypatch.setattr(cb_mod, "get_redis", lambda: r)
    monkeypatch.setattr(limits_mod, "get_redis", lambda: r)
    monkeypatch.setattr(limits_mod, "get_db_pool", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(chat, "enqueue_trace_event", lambda event, **kw: enqueued.append(event))
    monkeypatch.setattr(shadow_mod, "enqueue_trace_event", lambda event, **kw: enqueued.append(event))

    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "p1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "primary"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            },
        )
    )
    respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "s1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "shadow"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 6, "total_tokens": 16},
            },
        )
    )

    app = FastAPI()
    app.state.http_client = httpx.AsyncClient()
    app.state.providers = {"gemini": GeminiProvider(api_key="AIza_test"), "groq": GroqProvider(api_key="gsk_test")}
    app.dependency_overrides[get_authenticated_key] = lambda: _make_auth()
    app.include_router(chat.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={
                "Authorization": "Bearer tm_a",
                "X-Tomato-Cache": "bypass",
                "X-Tomato-Shadow-Model": "groq:openai/gpt-oss-120b",
            },
            json={"model": "auto", "messages": [{"role": "user", "content": "hello"}]},
        )
        await asyncio.sleep(0.1)

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "primary"
    shadow_events = [e for e in enqueued if e.is_shadow]
    assert len(shadow_events) == 1
    assert shadow_events[0].provider == "groq"
    assert shadow_events[0].model_used == "openai/gpt-oss-120b"
    assert shadow_events[0].total_tokens == 16
    await app.state.http_client.aclose()


# --- M7 Observability Endpoints ---

@pytest.mark.asyncio
async def test_observability_endpoints(monkeypatch: pytest.MonkeyPatch):
    now = datetime.now(timezone.utc)

    class _FakeConn:
        async def fetchrow(self, sql, *args):
            return {
                "total_requests": 10,
                "error_count": 1,
                "p50_latency_ms": 120.5,
                "p95_latency_ms": 480.2,
                "total_cost_inr": Decimal("0.123456"),
                "total_tokens": 1500,
                "cache_hits": 3,
                "fallback_count": 2,
                "pii_redacted_count": 1,
            }

        async def fetch(self, sql, *args):
            if "FROM teams" in sql:
                return [
                    {
                        "team_id": "t1",
                        "team_name": "alpha",
                        "routing_policy": "cheapest",
                        "budget_inr": Decimal("100.0"),
                        "requests": 10,
                        "error_count": 1,
                        "p50_latency_ms": 120.0,
                        "p95_latency_ms": 400.0,
                        "cache_hits": 3,
                        "total_tokens": 1500,
                        "spend_inr": Decimal("0.500000"),
                    }
                ]
            if "GROUP BY is_shadow" in sql:
                return [
                    {
                        "is_shadow": False,
                        "provider": "gemini",
                        "model_used": "gemini-3.5-flash-lite",
                        "count": 5,
                        "avg_latency_ms": 200.0,
                        "p95_latency_ms": 350.0,
                        "avg_cost_inr": Decimal("0.000500"),
                        "total_cost_inr": Decimal("0.002500"),
                        "error_count": 0,
                    },
                    {
                        "is_shadow": True,
                        "provider": "groq",
                        "model_used": "openai/gpt-oss-120b",
                        "count": 5,
                        "avg_latency_ms": 110.0,
                        "p95_latency_ms": 180.0,
                        "avg_cost_inr": Decimal("0.001200"),
                        "total_cost_inr": Decimal("0.006000"),
                        "error_count": 0,
                    },
                ]
            return [
                {
                    "id": "tr1",
                    "team_id": "t1",
                    "api_key_id": "k1",
                    "route": "cheapest",
                    "model_requested": "auto",
                    "model_used": "gemini-3.5-flash-lite",
                    "provider": "gemini",
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "cost_inr": Decimal("0.000252"),
                    "latency_ms": 120,
                    "ttft_ms": None,
                    "status_code": 200,
                    "error_type": None,
                    "cache_hit": False,
                    "fallback_used": False,
                    "pii_redacted": False,
                    "is_shadow": False,
                    "created_at": now,
                }
            ]

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    async def fake_cache_stats(team_id=None):
        return {"global": {"hits": 3, "misses": 7, "hit_rate": 0.3}, "active_entries": 4}

    monkeypatch.setattr(observability, "get_db_pool", lambda: _FakePool())
    monkeypatch.setattr(observability, "get_cache_stats", fake_cache_stats)

    app = FastAPI()
    app.include_router(observability.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r_ov = await c.get("/api/metrics/overview")
        r_tm = await c.get("/api/metrics/teams")
        r_tr = await c.get("/api/traces?limit=10")
        r_cs = await c.get("/api/cache/stats")
        r_sh = await c.get("/api/shadow/report")

    assert r_ov.status_code == 200 and r_ov.json()["total_requests"] == 10 and r_ov.json()["cache_hit_rate"] == 0.3
    assert r_tm.status_code == 200 and r_tm.json()["teams"][0]["remaining_budget_inr"] == 99.5
    assert r_tr.status_code == 200 and r_tr.json()["count"] == 1
    assert r_cs.status_code == 200 and r_cs.json()["active_entries"] == 4
    assert r_sh.status_code == 200 and r_sh.json()["shadow"]["count"] == 5 and len(r_sh.json()["by_model"]) == 2
