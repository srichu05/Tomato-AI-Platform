"""Phase 2 deterministic unit & contract tests (M2, M3, M5 + Bonus Hindi PII)."""

from decimal import Decimal
import json
import time
from typing import Any, Dict, List, Optional

import httpx
import pytest
import respx
from fastapi import FastAPI

from packages.shared.config import Settings
from packages.shared.models import AuthenticatedKey
from services.gateway import circuit_breaker as cb_mod
from services.gateway import limits as limits_mod
from services.gateway.auth import get_authenticated_key
from services.gateway.guardrails import (
    _VERHOEFF_D,
    _VERHOEFF_P,
    check_blocked_topics,
    is_valid_verhoeff,
    redact_messages,
    redact_text,
)
from services.gateway.providers.gemini import GeminiProvider
from services.gateway.providers.groq import GroqProvider
from services.gateway.routes import chat, health
from services.gateway.routing import parse_chaos_header, resolve_candidates

_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _make_verhoeff_number(prefix11: str) -> str:
    """Compute valid 12-digit Verhoeff number from an 11-digit prefix."""
    c = 0
    for idx, ch in enumerate(reversed(prefix11)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(idx + 1) % 8][int(ch)]]
    return prefix11 + str(_VERHOEFF_INV[c])


def _to_devanagari(text: str) -> str:
    return text.translate(str.maketrans("0123456789", "०१२३४५६७८९"))


class FakePipeline:
    def __init__(self, store: "FakeRedis") -> None:
        self._store = store
        self._ops: List[Any] = []

    def incr(self, key: str, amount: int = 1):
        self._ops.append(("incr", key, amount))
        return self

    def incrby(self, key: str, amount: int):
        self._ops.append(("incr", key, amount))
        return self

    def incrbyfloat(self, key: str, amount: float):
        self._ops.append(("incrbyfloat", key, amount))
        return self

    def expire(self, key: str, ttl: int):
        self._ops.append(("expire", key, ttl))
        return self

    def set(self, key: str, value: Any, ex: Optional[int] = None, nx: bool = False):
        self._ops.append(("set", key, str(value), nx))
        return self

    def delete(self, key: str):
        self._ops.append(("delete", key))
        return self

    async def execute(self):
        results = []
        for op in self._ops:
            kind = op[0]
            if kind == "incr":
                _, key, amt = op
                val = int(float(self._store.data.get(key, 0))) + int(amt)
                self._store.data[key] = str(val)
                results.append(val)
            elif kind == "incrbyfloat":
                _, key, amt = op
                val = float(self._store.data.get(key, 0.0)) + float(amt)
                self._store.data[key] = str(val)
                results.append(val)
            elif kind == "expire":
                results.append(True)
            elif kind == "set":
                _, key, val, nx = op
                if nx and key in self._store.data:
                    results.append(False)
                else:
                    self._store.data[key] = val
                    results.append(True)
            elif kind == "delete":
                _, key = op
                self._store.data.pop(key, None)
                results.append(1)
        self._ops.clear()
        return results


class FakeRedis:
    def __init__(self) -> None:
        self.data: Dict[str, str] = {}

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

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)


def _make_settings(**overrides: Any) -> Settings:
    defaults: Dict[str, Any] = dict(
        _env_file=None,
        groq_api_key="gsk_test",
        gemini_api_key="AIza_test",
        max_retries=1,
        cb_failure_threshold=2,
        cb_cooldown_seconds=1,
        cb_half_open_max_calls=1,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _make_auth(**overrides: Any) -> AuthenticatedKey:
    defaults = dict(
        api_key_id="00000000-0000-0000-0000-000000000011",
        team_id="00000000-0000-0000-0000-000000000022",
        team_name="phase2-team",
        routing_policy="fastest",
        rpm_limit=60,
        budget_inr=Decimal("100.0"),
        token_budget=1_000_000,
        blocked_topics=[],
    )
    defaults.update(overrides)
    return AuthenticatedKey(**defaults)


def _build_app(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: FakeRedis,
    auth: AuthenticatedKey,
    settings: Optional[Settings] = None,
) -> FastAPI:
    cfg = settings or _make_settings()
    monkeypatch.setattr(chat, "get_settings", lambda: cfg)
    monkeypatch.setattr(health, "get_settings", lambda: cfg)
    monkeypatch.setattr(cb_mod, "get_redis", lambda: fake_redis)
    monkeypatch.setattr(limits_mod, "get_redis", lambda: fake_redis)
    # Prevent real DB hydration attempts in offline unit tests
    def _no_db():
        raise RuntimeError("offline test")

    monkeypatch.setattr(limits_mod, "get_db_pool", _no_db)

    app = FastAPI()
    app.state.http_client = httpx.AsyncClient()
    app.state.providers = {
        "groq": GroqProvider(api_key="gsk_test"),
        "gemini": GeminiProvider(api_key="AIza_test"),
    }
    app.dependency_overrides[get_authenticated_key] = lambda: auth
    app.include_router(health.router)
    app.include_router(chat.router)
    return app


# --- M2 Routing & Chaos ---

def test_routing_policies_and_explicit_fallback():
    cfg = _make_settings()
    providers = {
        "groq": GroqProvider(api_key="gsk_test"),
        "gemini": GeminiProvider(api_key="AIza_test"),
    }

    cheapest = resolve_candidates("auto", "cheapest", ["groq", "gemini"], providers, cfg)
    assert [(c.provider, c.model) for c in cheapest] == [
        ("gemini", "gemini-3.5-flash-lite"),
        ("groq", "openai/gpt-oss-20b"),
    ]

    fastest = resolve_candidates("auto", "fastest", ["groq", "gemini"], providers, cfg)
    assert [(c.provider, c.model) for c in fastest] == [
        ("groq", "openai/gpt-oss-20b"),
        ("gemini", "gemini-3.5-flash-lite"),
    ]

    quality = resolve_candidates("auto", "best_quality", ["groq", "gemini"], providers, cfg)
    assert [(c.provider, c.model) for c in quality] == [
        ("groq", "openai/gpt-oss-120b"),
        ("gemini", "gemini-3.5-flash-lite"),
    ]

    explicit = resolve_candidates("gemini-3.5-flash-lite", "fastest", ["groq", "gemini"], providers, cfg)
    assert [c.provider for c in explicit] == ["gemini", "groq"]


def test_parse_chaos_header():
    assert parse_chaos_header("fail-provider=Groq") == {"groq"}
    assert parse_chaos_header("fail-provider=groq, gemini") == {"groq", "gemini"}
    assert parse_chaos_header(None) == set()


@pytest.mark.asyncio
@respx.mock
async def test_chaos_header_falls_back_without_poisoning_cb(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(routing_policy="fastest"))

    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "g1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x", "X-Tomato-Chaos": "fail-provider=groq"},
            json={"model": "auto", "messages": [{"role": "user", "content": "ping"}]},
        )
        cb_resp = await c.get("/api/circuit-breakers")

    assert resp.status_code == 200
    assert resp.headers["x-tomato-provider"] == "gemini"
    assert resp.headers["x-tomato-fallback"] == "true"
    assert cb_resp.status_code == 200
    assert cb_resp.json()["providers"]["groq"]["state"] == "closed"
    assert cb_resp.json()["providers"]["groq"]["failures"] == 0
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_circuit_breaker_state_transitions():
    r = FakeRedis()
    cfg = _make_settings(cb_failure_threshold=2, cb_cooldown_seconds=1, cb_half_open_max_calls=1)
    cb = cb_mod.CircuitBreaker(cfg, redis_client=r)

    assert await cb.allow_request("groq") is True
    assert await cb.record_failure("groq") == "closed"
    assert await cb.record_failure("groq") == "open"
    assert await cb.allow_request("groq") is False

    # Simulate cooldown expired -> transitions to half_open and allows 1 probe
    r.data["cb:groq:open_until"] = str(time.time() - 5)
    assert await cb.allow_request("groq") is True
    # Second concurrent probe blocked
    assert await cb.allow_request("groq") is False

    # Probe failure re-opens immediately
    assert await cb.record_failure("groq") == "open"
    r.data["cb:groq:open_until"] = str(time.time() - 5)
    assert await cb.allow_request("groq") is True

    # Probe success closes cleanly
    await cb.record_success("groq")
    status = await cb.get_status(["groq"])
    assert status["groq"]["state"] == "closed"
    assert status["groq"]["failures"] == 0


# --- M3 RPM & Budgets ---

@pytest.mark.asyncio
@respx.mock
async def test_rpm_limit_and_budget_enforcement(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(rpm_limit=2, routing_policy="cheapest"))

    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "g2",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200},
            },
        )
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r1 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_x"}, json={"model": "auto", "messages": [{"role": "user", "content": "1"}]})
        r2 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_x"}, json={"model": "auto", "messages": [{"role": "user", "content": "2"}]})
        r3 = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_x"}, json={"model": "auto", "messages": [{"role": "user", "content": "3"}]})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "retry-after" in r3.headers
    assert r3.json()["detail"]["error"]["code"] == "rpm_limit_exceeded"

    # INR budget exceeded check
    r_b = FakeRedis()
    r_b.data["budget:inr:00000000-0000-0000-0000-000000000022"] = "10.50"
    r_b.data["budget:tokens:00000000-0000-0000-0000-000000000022"] = "500"
    app_b = _build_app(monkeypatch, r_b, _make_auth(budget_inr=Decimal("10.00")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_b), base_url="http://test") as c:
        rb = await c.post("/v1/chat/completions", headers={"Authorization": "Bearer tm_x"}, json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
    assert rb.status_code == 429
    assert rb.json()["detail"]["error"]["code"] == "budget_exceeded"

    await app.state.http_client.aclose()
    await app_b.state.http_client.aclose()


# --- M5 PII + Bonus Hindi PII & Blocked Topics ---

def test_pii_redaction_english_aadhaar_pan_and_hindi():
    valid_aadhaar = _make_verhoeff_number("23456789012")
    assert is_valid_verhoeff(valid_aadhaar) is True
    spaced_aadhaar = f"{valid_aadhaar[:4]} {valid_aadhaar[4:8]} {valid_aadhaar[8:]}"

    invalid_12 = "23456789012" + str((int(valid_aadhaar[-1]) + 1) % 10)
    assert is_valid_verhoeff(invalid_12) is False

    # English phone, email, PAN, valid Aadhaar
    sample = f"Call +91 9876543210, email a@tomato.in, PAN ABCDE1234F, Aadhaar {spaced_aadhaar}"
    out, changed, types = redact_text(sample)
    assert changed is True
    assert "[PHONE_REDACTED]" in out
    assert "[EMAIL_REDACTED]" in out
    assert "[PAN_REDACTED]" in out
    assert "[AADHAAR_REDACTED]" in out
    assert "9876543210" not in out
    assert "ABCDE1234F" not in out
    assert valid_aadhaar not in out.replace(" ", "")

    # Invalid 12-digit ID must NOT be redacted
    inv_out, inv_changed, _ = redact_text(f"Order tracking ref {invalid_12}")
    assert inv_changed is False
    assert invalid_12 in inv_out

    # Bonus Hindi Devanagari phone & Aadhaar
    hi_phone = _to_devanagari("9876543210")
    hi_aadhaar = _to_devanagari(spaced_aadhaar)
    hi_sample = f"मेरा नंबर {hi_phone} और आधार नंबर {hi_aadhaar} है"
    hi_out, hi_changed, hi_types = redact_text(hi_sample)
    assert hi_changed is True
    assert "[PHONE_REDACTED]" in hi_out
    assert "[AADHAAR_REDACTED]" in hi_out
    assert hi_phone not in hi_out

    # Hindi cue word WITHOUT any identifier value must stay intact
    cue_only = "आधार कार्ड कहाँ अपलोड करें?"
    cue_out, cue_changed, _ = redact_text(cue_only)
    assert cue_changed is False
    assert cue_out == cue_only

    # Message helper preserves structure
    msgs, msg_changed, _ = redact_messages([{"role": "user", "content": "Email test@example.com"}])
    assert msg_changed is True
    assert msgs[0]["content"] == "Email [EMAIL_REDACTED]"


def test_blocked_topics_english_and_hindi():
    assert check_blocked_topics([{"role": "user", "content": "Tell me about Crypto tips"}], ["crypto"]) == "crypto"
    assert check_blocked_topics([{"role": "user", "content": "जुआ खेलने के टिप्स"}], ["जुआ"]) == "जुआ"
    assert check_blocked_topics([{"role": "user", "content": "Where is my order?"}], ["crypto"]) is None


@pytest.mark.asyncio
@respx.mock
async def test_blocked_topic_rejected_before_provider(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(blocked_topics=["gambling"]))
    route = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(return_value=httpx.Response(200))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Best gambling site?"}]},
        )
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"]["code"] == "blocked_topic"
    assert len(route.calls) == 0
    await app.state.http_client.aclose()


# --- M5 JSON Schema Repair Retry & M3 Usage Accounting ---

@pytest.mark.asyncio
@respx.mock
async def test_json_schema_repair_retry_once_and_accumulates_usage(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(routing_policy="cheapest"))

    responses = [
        httpx.Response(
            200,
            json={
                "id": "1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "not json"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            },
        ),
        httpx.Response(
            200,
            json={
                "id": "2",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": '```json\n{"status": "approved"}\n```'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
            },
        ),
    ]
    route = respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(side_effect=responses)

    schema = {
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
    }

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "approve"}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "resp", "schema": schema}},
            },
        )

    assert resp.status_code == 200
    assert len(route.calls) == 2
    assert resp.headers["x-tomato-schema-repaired"] == "true"
    assert json.loads(resp.json()["choices"][0]["message"]["content"]) == {"status": "approved"}
    assert resp.json()["usage"]["total_tokens"] == 75
    assert int(float(r.data["budget:tokens:00000000-0000-0000-0000-000000000022"])) == 75
    await app.state.http_client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_json_schema_double_failure_returns_422(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(routing_policy="cheapest"))

    bad = httpx.Response(
        200,
        json={
            "id": "bad",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"wrong": 1}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )
    route = respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(side_effect=[bad, bad])

    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "check"}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "check", "schema": schema}},
            },
        )

    assert resp.status_code == 422
    assert len(route.calls) == 2
    assert resp.json()["detail"]["error"]["code"] == "schema_validation_failed"
    assert int(float(r.data["budget:tokens:00000000-0000-0000-0000-000000000022"])) == 30
    await app.state.http_client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_sse_stream_tracks_usage_and_updates_valkey(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(routing_policy="cheapest"))

    sse = (
        b'data: {"id":"s1","choices":[{"index":0,"delta":{"content":"Hi"}}]}\n\n'
        b'data: {"id":"s1","choices":[],"usage":{"prompt_tokens":30,"completion_tokens":20,"total_tokens":50}}\n\n'
        b"data: [DONE]\n\n"
    )
    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=sse)
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
        )

    assert resp.status_code == 200
    assert resp.headers["x-tomato-cost-inr"] == "stream"
    assert resp.headers["x-tomato-provider"] == "gemini"
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    assert int(float(r.data["budget:tokens:00000000-0000-0000-0000-000000000022"])) == 50
    assert float(r.data["budget:inr:00000000-0000-0000-0000-000000000022"]) > 0
    await app.state.http_client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_retry_on_503_and_no_retry_on_400(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    app = _build_app(monkeypatch, r, _make_auth(routing_policy="fastest"), _make_settings(max_retries=1, cb_failure_threshold=5))

    # Avoid slow real sleeps in unit test
    async def _fast_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr(chat.asyncio, "sleep", _fast_sleep)

    groq_route = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(503, json={"error": {"message": "overloaded"}}),
            httpx.Response(
                200,
                json={
                    "id": "ok",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "recovered"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                },
            ),
        ]
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 200
    assert len(groq_route.calls) == 2
    assert resp.headers["x-tomato-provider"] == "groq"

    # Non-retryable 400 should NOT retry (adds exactly 1 call -> total 3)
    calls_before = len(groq_route.calls)
    respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(400, json={"error": {"message": "bad request"}})
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r400 = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_x"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert r400.status_code == 400
    assert len(groq_route.calls) - calls_before == 1
    await app.state.http_client.aclose()
