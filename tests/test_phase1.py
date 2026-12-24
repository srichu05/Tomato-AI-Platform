"""Phase 1 unit & contract tests (offline/mocked, fast and deterministic)."""

from decimal import Decimal
import json
from typing import Any, Dict

import httpx
import pytest
import respx
from fastapi import FastAPI

from packages.shared.config import Settings
from packages.shared.models import AuthenticatedKey, generate_api_key, hash_api_key
from packages.shared.pricing import calculate_cost_inr
from services.gateway.auth import get_authenticated_key
from services.gateway.providers.gemini import GeminiProvider
from services.gateway.providers.groq import GroqProvider
from services.gateway.routes import chat, eval_hooks, health


def _make_fake_auth(routing_policy: str = "cheapest") -> AuthenticatedKey:
    return AuthenticatedKey(
        api_key_id="00000000-0000-0000-0000-000000000001",
        team_id="00000000-0000-0000-0000-000000000002",
        team_name="test-team",
        routing_policy=routing_policy,
        rpm_limit=60,
        budget_inr=Decimal("100.0"),
        token_budget=1_000_000,
        blocked_topics=[],
    )


def _build_test_app(monkeypatch: pytest.MonkeyPatch, enable_eval: bool = True) -> FastAPI:
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_test",
        gemini_api_key="AIza_test",
        enable_eval_hooks=enable_eval,
        run_in_process_worker=False,
    )
    monkeypatch.setattr("services.gateway.routes.health.get_settings", lambda: settings)
    monkeypatch.setattr("services.gateway.routes.eval_hooks.get_settings", lambda: settings)
    monkeypatch.setattr("services.gateway.routes.chat.get_settings", lambda: settings)

    app = FastAPI()
    app.state.http_client = httpx.AsyncClient()
    app.state.providers = {
        "groq": GroqProvider(api_key="gsk_test"),
        "gemini": GeminiProvider(api_key="AIza_test"),
    }
    app.include_router(health.router)
    app.include_router(chat.router)
    if enable_eval:
        app.include_router(eval_hooks.router)
    return app


def test_pricing_calculations():
    # 1M prompt + 1M completion on llama-3.1-8b-instant = 4.20 + 6.72 = 10.92 INR
    assert calculate_cost_inr("llama-3.1-8b-instant", 1_000_000, 1_000_000) == Decimal("10.920000")
    # 100k prompt + 50k completion on gemini-2.5-flash = 2.52 + 10.50 = 13.02 INR
    assert calculate_cost_inr("gemini-2.5-flash", 100_000, 50_000) == Decimal("13.020000")
    # Embeddings have 0 output cost
    assert calculate_cost_inr("gemini-embedding-001", 1_000_000, 0) == Decimal("12.600000")


def test_api_key_generation_and_hashing():
    raw, prefix, digest = generate_api_key()
    assert raw.startswith("tm_")
    assert prefix == raw[:11]
    assert digest == hash_api_key(raw)
    assert len(digest) == 64


@pytest.mark.asyncio
async def test_health_ok_and_degraded(monkeypatch: pytest.MonkeyPatch):
    app = _build_test_app(monkeypatch)

    async def ok() -> bool:
        return True

    async def fail() -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(health, "check_redis_health", ok)
    monkeypatch.setattr(health, "check_db_health", ok)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["redis"] == "ok"
    assert body["postgres"] == "ok"
    assert body["providers"] == ["groq", "gemini"]

    monkeypatch.setattr(health, "check_redis_health", fail)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp2 = await c.get("/health")
    assert resp2.status_code == 503
    assert resp2.json()["redis"] == "error"
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_eval_providers_and_team(monkeypatch: pytest.MonkeyPatch):
    app = _build_test_app(monkeypatch, enable_eval=True)

    class _FakeConn:
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def transaction(self):
            return self._Tx()

        async def fetchval(self, *args):
            return "11111111-1111-1111-1111-111111111111"

        async def execute(self, *args):
            return "INSERT 0 1"

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    monkeypatch.setattr(eval_hooks, "get_db_pool", lambda: _FakePool())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r_prov = await c.get("/api/eval/providers")
        assert r_prov.status_code == 200
        assert r_prov.json() == {"providers": ["groq", "gemini"]}

        r_team = await c.post(
            "/api/eval/team",
            json={"rpm": 30, "budget_inr": 50.0, "blocked_topics": ["crypto"]},
        )
        assert r_team.status_code == 200
        assert r_team.json()["api_key"].startswith("tm_")

        # Optional empty body also works
        r_empty = await c.post("/api/eval/team")
        assert r_empty.status_code == 200
        assert r_empty.json()["api_key"].startswith("tm_")
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_chat_requires_bearer_auth(monkeypatch: pytest.MonkeyPatch):
    app = _build_test_app(monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 401
    await app.state.http_client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_chat_non_stream_auto_and_tools_passthrough(monkeypatch: pytest.MonkeyPatch):
    app = _build_test_app(monkeypatch)
    # Phase 2 maps "fastest" -> groq first ("cheapest" -> gemini first)
    app.dependency_overrides[get_authenticated_key] = lambda: _make_fake_auth("fastest")

    captured: Dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": "llama-3.1-8b-instant",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "lookup_order", "arguments": "{\"order_id\":\"ORD-1\"}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    respx.post("https://api.groq.com/openai/v1/chat/completions").mock(side_effect=_handler)

    tools = [
        {
            "type": "function",
            "function": {
                "name": "lookup_order",
                "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}},
            },
        }
    ]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_fake"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Check ORD-1"}],
                "tools": tools,
                "tool_choice": "auto",
            },
        )

    assert resp.status_code == 200
    assert resp.headers["x-tomato-provider"] == "groq"
    assert captured["body"]["model"] == "openai/gpt-oss-20b"
    assert captured["body"]["tools"] == tools
    assert captured["body"]["tool_choice"] == "auto"
    assert resp.json()["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "lookup_order"
    await app.state.http_client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_chat_streaming_sse_headers_and_usage(monkeypatch: pytest.MonkeyPatch):
    app = _build_test_app(monkeypatch)
    app.dependency_overrides[get_authenticated_key] = _make_fake_auth

    sse_body = (
        b'data: {"id":"c1","choices":[{"index":0,"delta":{"content":"Hello"}}]}\n\n'
        b'data: {"id":"c1","choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        b"data: [DONE]\n\n"
    )
    route = respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_body,
        )
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer tm_fake"},
            json={
                "model": "gemini-2.5-flash",
                "stream": True,
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    assert resp.headers["x-tomato-provider"] == "gemini"
    assert b'"content":"Hello"' in resp.content
    assert b"data: [DONE]" in resp.content

    sent_payload = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert sent_payload["stream"] is True
    assert sent_payload["stream_options"] == {"include_usage": True}
    await app.state.http_client.aclose()
