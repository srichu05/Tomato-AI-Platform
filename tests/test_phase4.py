"""Deterministic tests for control plane, prompt registry, evals, refund agent & MCP server."""

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from typing import Any, Dict, List

import httpx
import pytest
from fastapi import FastAPI

from apps.refund_agent import agent as refund_agent
from packages.shared.config import Settings
from services.gateway.routes import control_plane, prompts
from services.mcp_server import server as mcp_server
from services.worker import eval_runner


class FakeRedis:
    def __init__(self) -> None:
        self.data: Dict[str, str] = {}
        self.deleted: List[str] = []

    async def get(self, key: str):
        return self.data.get(key)

    async def set(self, key: str, value: str, ex=None):
        self.data[key] = value
        return True

    async def delete(self, *keys: str):
        for k in keys:
            self.deleted.append(k)
            self.data.pop(k, None)
        return len(keys)


# --- Control Plane CRUD & Cache Invalidation ---

@pytest.mark.asyncio
async def test_control_plane_auth_and_invalidation(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    r.data["apikey:hash_one"] = '{"team_id":"t1"}'
    cfg = Settings(_env_file=None, admin_api_key="super-secret-admin")

    monkeypatch.setattr(control_plane, "get_settings", lambda: cfg)
    monkeypatch.setattr(control_plane, "get_redis", lambda: r)

    class _FakeConn:
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def transaction(self):
            return self._Tx()

        async def fetchrow(self, sql, *args):
            return {
                "id": "t1",
                "name": "Payments",
                "routing_policy": "fastest",
                "budget_inr": Decimal("200.0"),
                "token_budget": 500000,
                "blocked_topics": ["crypto"],
            }

        async def fetch(self, sql, *args):
            if "SELECT key_hash FROM api_keys" in sql:
                return [{"key_hash": "hash_one"}]
            return []

        async def fetchval(self, sql, *args):
            if "UPDATE api_keys" in sql:
                return "hash_one"
            return "id-1"

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    monkeypatch.setattr(control_plane, "get_db_pool", lambda: _FakePool())

    app = FastAPI()
    app.include_router(control_plane.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        # Missing admin key -> 401
        r_unauth = await c.post("/api/teams", json={"name": "Payments"})
        assert r_unauth.status_code == 401

        # Valid admin key -> creates team + key
        r_ok = await c.post(
            "/api/teams",
            headers={"X-Admin-Key": "super-secret-admin"},
            json={"name": "Payments", "routing_policy": "fastest", "budget_inr": 200.0},
        )
        assert r_ok.status_code == 201
        assert r_ok.json()["api_key"].startswith("tm_")

        # PATCH invalidates cached Valkey apikey:* immediately
        r_patch = await c.patch(
            "/api/teams/t1",
            headers={"X-Admin-Key": "super-secret-admin"},
            json={"routing_policy": "best_quality", "blocked_topics": ["crypto"]},
        )
        assert r_patch.status_code == 200
        assert "apikey:hash_one" in r.deleted

        # DELETE revokes key + invalidates cache
        r.data["apikey:hash_one"] = "cached"
        r_del = await c.delete(
            "/api/keys/k1",
            headers={"Authorization": "Bearer super-secret-admin"},
        )
        assert r_del.status_code == 200 and r_del.json()["revoked"] is True
        assert "apikey:hash_one" not in r.data


# --- M6 Prompt Registry & Eval Runner ---

def test_prompt_variables_and_scoring():
    vars_found = eval_runner.extract_variables("Order {{order_id}} for {{customer_name}} ({{order_id}})")
    assert vars_found == ["order_id", "customer_name"]
    rendered = eval_runner.render_template("Hi {{name}}, order {{order_id}}", {"name": "Aarav", "order_id": "ORD-1"})
    assert rendered == "Hi Aarav, order ORD-1"

    kw_score, _ = eval_runner.score_eval_item("Your order is eligible for a 7-day refund.", {"expected_keywords": ["eligible", "refund", "7"]})
    assert kw_score == 1.0

    json_score, _ = eval_runner.score_eval_item('{"eligible": true, "reason": "ok"}', {"expected_json_keys": ["eligible", "reason"]})
    assert json_score == 1.0


@pytest.mark.asyncio
async def test_prompt_promotion_refreshes_valkey_cache(monkeypatch: pytest.MonkeyPatch):
    r = FakeRedis()
    monkeypatch.setattr(prompts, "get_redis", lambda: r)

    class _FakeConn:
        async def fetchrow(self, sql, *args):
            return {
                "prompt_id": "p1",
                "name": "tomato_refund_policy",
                "description": "desc",
                "version_id": "v2",
                "version": 2,
                "template": "Hello {{name}}",
                "variables": ["name"],
                "model": "openai/gpt-oss-20b",
            }

        async def execute(self, sql, *args):
            return "UPDATE 1"

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    monkeypatch.setattr(prompts, "get_db_pool", lambda: _FakePool())

    app = FastAPI()
    app.include_router(prompts.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        rp = await c.post("/api/prompts/p1/promote", json={"version_id": "v2"})
        assert rp.status_code == 200 and rp.json()["version"] == 2
        assert "prompt:active:tomato_refund_policy" in r.data

        ra = await c.get("/api/prompts/active/tomato_refund_policy")
        assert ra.status_code == 200 and ra.json()["version_id"] == "v2"


@pytest.mark.asyncio
async def test_eval_runner_compares_versions_and_models():
    updated: List[Any] = []

    class _FakeConn:
        async def fetch(self, sql, *args):
            return [
                {"id": "v1", "version": 1, "template": "Brief {{order_id}}"},
                {"id": "v2", "version": 2, "template": "Detailed {{order_id}}"},
            ]

        async def fetchrow(self, sql, *args):
            return {
                "id": "d1",
                "name": "refund_qa",
                "items": json.dumps([
                    {"id": "1", "input": "refund?", "variables": {"order_id": "ORD-1"}, "expected_keywords": ["eligible", "refund"]}
                ]),
            }

        async def execute(self, sql, *args):
            updated.append(args)

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    async def fake_caller(model_name: str, messages: List[Dict[str, Any]]):
        is_v2 = "Detailed" in messages[0]["content"]
        text = "Your order is eligible for a full refund." if is_v2 else "Maybe later."
        return (
            {
                "choices": [{"message": {"content": text}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            },
            "groq" if "gpt-oss" in model_name else "gemini",
        )

    cfg = Settings(_env_file=None, groq_api_key="gsk_test", gemini_api_key="AIza_test")
    async with httpx.AsyncClient() as hc:
        res = await eval_runner.run_eval_job(
            run_id="run-1",
            prompt_id="p1",
            dataset_id="d1",
            version_ids=["v1", "v2"],
            models=["openai/gpt-oss-20b", "gemini-3.5-flash-lite"],
            http_client=hc,
            providers={},
            settings=cfg,
            db_pool=_FakePool(),
            llm_caller=fake_caller,
        )

    matrix = res["matrix"]
    assert len(matrix) == 4
    v1_scores = [m["accuracy"] for m in matrix if m["version"] == 1]
    v2_scores = [m["accuracy"] for m in matrix if m["version"] == 2]
    assert all(s == 0.0 for s in v1_scores)
    assert all(s == 1.0 for s in v2_scores)
    assert all(m["total_cost_inr"] > 0 for m in matrix)
    assert len(updated) == 1


# --- M8 Refund Agent ---

@pytest.mark.asyncio
async def test_refund_agent_tool_calling_loop():
    orders = {
        "ORD-1001": {
            "order_id": "ORD-1001",
            "customer_name": "Aarav",
            "status": "delivered",
            "total_inr": Decimal("499.00"),
            "delivered_at": datetime.now(timezone.utc) - timedelta(days=2),
            "items": [{"name": "Dosa"}],
            "refund_status": "none",
        }
    }

    class _FakeConn:
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def transaction(self):
            return self._Tx()

        async def fetchrow(self, sql, oid):
            return orders.get(oid)

        async def execute(self, sql, oid):
            if "UPDATE mock_orders" in sql and oid in orders:
                orders[oid]["refund_status"] = "refunded"

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    # Mock gateway /v1/chat/completions performing 2 tool-calling turns + final reply
    step = {"i": 0}

    def _gateway_handler(req: httpx.Request) -> httpx.Response:
        step["i"] += 1
        if step["i"] == 1:
            return httpx.Response(200, json={
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "c1", "type": "function", "function": {"name": "get_order", "arguments": '{"order_id":"ORD-1001"}'}},
                            {"id": "c2", "type": "function", "function": {"name": "check_refund_eligibility", "arguments": '{"order_id":"ORD-1001"}'}},
                        ],
                    }
                }]
            })
        if step["i"] == 2:
            return httpx.Response(200, json={
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "c3", "type": "function", "function": {"name": "issue_refund", "arguments": '{"order_id":"ORD-1001","reason":"Within 7 days"}'}},
                        ],
                    }
                }]
            })
        return httpx.Response(200, json={
            "choices": [{
                "message": {"role": "assistant", "content": "Your refund of ₹499 for ORD-1001 has been issued."}
            }]
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(_gateway_handler)) as c:
        out = await refund_agent.run_refund_agent(
            message="Please refund ORD-1001",
            api_key="tm_agent",
            http_client=c,
            db_pool=_FakePool(),
            gateway_base_url="http://mock/v1",
        )

    assert out["order_updated"] is True
    assert orders["ORD-1001"]["refund_status"] == "refunded"
    assert [tc["tool"] for tc in out["tool_calls"]] == ["get_order", "check_refund_eligibility", "issue_refund"]
    assert "499" in out["reply"]


# --- Bonus MCP Server ---

@pytest.mark.asyncio
async def test_mcp_server_tools():
    now = datetime.now(timezone.utc)

    class _FakeConn:
        async def fetch(self, sql, *args):
            if "FROM teams" in sql:
                return [{"team_id": "t1", "team_name": "Tomato Support", "requests": 12, "total_tokens": 5000, "spend_inr": Decimal("1.250000")}]
            if "GROUP BY 1" in sql:
                return [{"provider": "groq", "requests": 10, "error_count": 1, "fallback_count": 0, "p50_latency_ms": 150.0, "p95_latency_ms": 300.0}]
            return [{
                "id": "tr1", "team_id": "t1", "route": "cheapest", "provider": "gemini",
                "model_used": "gemini-3.5-flash-lite", "total_tokens": 50, "cost_inr": Decimal("0.001"),
                "latency_ms": 200, "status_code": 200, "cache_hit": False, "fallback_used": False,
                "pii_redacted": False, "is_shadow": False, "created_at": now,
            }]

    class _FakePool:
        class _Acquire:
            async def __aenter__(self):
                return _FakeConn()

            async def __aexit__(self, *args):
                return False

        def acquire(self):
            return self._Acquire()

    r = FakeRedis()
    top = await mcp_server._query_top_spending_team(hours=24, db_pool=_FakePool())
    errs = await mcp_server._query_provider_error_rates(hours=24, db_pool=_FakePool())
    cbs = await mcp_server._query_circuit_breaker_status(redis_client=r)
    traces = await mcp_server._query_recent_traces(limit=5, db_pool=_FakePool())

    assert top["top_team"]["team_name"] == "Tomato Support"
    assert errs["providers"][0]["error_rate"] == 0.1
    assert "providers" in cbs
    assert traces["count"] == 1
