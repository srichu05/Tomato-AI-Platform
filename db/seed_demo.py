"""Idempotent demo seed script for Tomato AI Platform.

Run via: `python -m db.seed_demo`
Safe to run repeatedly — never prints raw API keys or overwrites a promoted prompt version.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Dict, List

import asyncpg

from packages.shared.config import get_settings
from packages.shared.db import parse_asyncpg_dsn
from packages.shared.models import generate_api_key

DEMO_TEAMS: List[Dict[str, Any]] = [
    {
        "name": "Tomato Support",
        "routing_policy": "cheapest",
        "budget_inr": 500.0,
        "token_budget": 5_000_000,
        "blocked_topics": ["cryptocurrency", "gambling"],
        "rpm_limit": 120,
    },
    {
        "name": "Refund Agent",
        "routing_policy": "fastest",
        "budget_inr": 250.0,
        "token_budget": 2_000_000,
        "blocked_topics": [],
        "rpm_limit": 60,
    },
]

DEMO_PROMPT_NAME = "tomato_refund_policy"
DEMO_PROMPT_V1 = (
    "You are Tomato's refund assistant. Order {{order_id}} for {{customer_name}}. "
    "Answer briefly whether a refund applies under our {{policy_days}}-day policy."
)
DEMO_PROMPT_V2 = (
    "You are Tomato's empathetic refund resolution assistant helping {{customer_name}} "
    "with order {{order_id}}.\n"
    "Policy rules:\n"
    "- Delivered orders are eligible for a full refund within {{policy_days}} days of delivery.\n"
    "- Damaged or missing items are always eligible for a refund.\n"
    "- Cancelled or already refunded orders are not eligible.\n"
    "State the refund eligibility decision clearly with a concise next step. "
    "If order-lookup tools are provided in this session, use them before promising or issuing a refund."
)

DEMO_DATASET_NAME = "refund_qa_eval"
DEMO_EVAL_ITEMS: List[Dict[str, Any]] = [
    {
        "id": "case-1",
        "input": "Customer asks for refund on a delivered order placed 2 days ago.",
        "variables": {"order_id": "ORD-1001", "customer_name": "Aarav Sharma", "policy_days": "7"},
        "expected_keywords": ["eligible", "refund", "7"],
    },
    {
        "id": "case-2",
        "input": "Customer received a damaged item and wants a refund.",
        "variables": {"order_id": "ORD-1002", "customer_name": "Priya Nair", "policy_days": "7"},
        "expected_keywords": ["eligible", "refund", "damaged"],
    },
    {
        "id": "case-3",
        "input": "Customer reports an item was missing from their delivery.",
        "variables": {"order_id": "ORD-1003", "customer_name": "Rohan Verma", "policy_days": "7"},
        "expected_keywords": ["eligible", "refund", "missing"],
    },
    {
        "id": "case-4",
        "input": "Customer asks for refund on an order delivered 15 days ago.",
        "variables": {"order_id": "ORD-1004", "customer_name": "Meera Iyer", "policy_days": "7"},
        "expected_keywords": ["not", "7"],
    },
    {
        "id": "case-5",
        "input": "Customer asks for another refund on an already refunded order.",
        "variables": {"order_id": "ORD-1005", "customer_name": "Kabir Patel", "policy_days": "7"},
        "expected_keywords": ["already", "refund"],
    },
]


def _build_mock_orders() -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    return [
        {
            "order_id": "ORD-1001",
            "customer_name": "Aarav Sharma",
            "status": "delivered",
            "total_inr": 499.00,
            "delivered_at": now - timedelta(days=2),
            "items": [{"name": "Masala Dosa Combo", "qty": 1, "price_inr": 299}, {"name": "Filter Coffee", "qty": 2, "price_inr": 100}],
            "refund_status": "none",
        },
        {
            "order_id": "ORD-1002",
            "customer_name": "Priya Nair",
            "status": "damaged",
            "total_inr": 1299.00,
            "delivered_at": now - timedelta(days=1),
            "items": [{"name": "Ceramic Dinner Bowl Set", "qty": 1, "price_inr": 1299}],
            "refund_status": "none",
        },
        {
            "order_id": "ORD-1003",
            "customer_name": "Rohan Verma",
            "status": "missing_item",
            "total_inr": 650.00,
            "delivered_at": now - timedelta(days=3),
            "items": [{"name": "Paneer Butter Masala", "qty": 2, "price_inr": 325}],
            "refund_status": "none",
        },
        {
            "order_id": "ORD-1004",
            "customer_name": "Meera Iyer",
            "status": "delivered",
            "total_inr": 899.00,
            "delivered_at": now - timedelta(days=15),
            "items": [{"name": "Hyderabadi Biryani Family Pack", "qty": 1, "price_inr": 899}],
            "refund_status": "none",
        },
        {
            "order_id": "ORD-1005",
            "customer_name": "Kabir Patel",
            "status": "delivered",
            "total_inr": 349.00,
            "delivered_at": now - timedelta(days=3),
            "items": [{"name": "Veg Hakka Noodles", "qty": 1, "price_inr": 349}],
            "refund_status": "refunded",
        },
        {
            "order_id": "ORD-1006",
            "customer_name": "Ananya Rao",
            "status": "cancelled",
            "total_inr": 720.00,
            "delivered_at": None,
            "items": [{"name": "Margherita Pizza Large", "qty": 1, "price_inr": 720}],
            "refund_status": "none",
        },
        {
            "order_id": "ORD-1007",
            "customer_name": "Vikram Singh",
            "status": "delivered",
            "total_inr": 2499.00,
            "delivered_at": now - timedelta(days=1),
            "items": [{"name": "Party Feast Platter", "qty": 1, "price_inr": 2499}],
            "refund_status": "none",
        },
    ]


async def seed_demo() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")

    dsn, kwargs = parse_asyncpg_dsn(settings.database_url)
    conn = await asyncpg.connect(dsn=dsn, timeout=15, **kwargs)
    try:
        async with conn.transaction():
            # 1. Teams
            teams_created = 0
            for t in DEMO_TEAMS:
                existing_id = await conn.fetchval("SELECT id FROM teams WHERE name = $1 LIMIT 1", t["name"])
                if existing_id is None:
                    team_id = await conn.fetchval(
                        """
                        INSERT INTO teams (name, routing_policy, budget_inr, token_budget, blocked_topics)
                        VALUES ($1, $2, $3, $4, $5::jsonb)
                        RETURNING id
                        """,
                        t["name"],
                        t["routing_policy"],
                        t["budget_inr"],
                        t["token_budget"],
                        json.dumps(t["blocked_topics"]),
                    )
                    _, key_prefix, key_hash = generate_api_key(prefix="tm_")
                    await conn.execute(
                        """
                        INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm_limit, is_active)
                        VALUES ($1, $2, $3, $4, true)
                        """,
                        team_id,
                        key_hash,
                        key_prefix,
                        t["rpm_limit"],
                    )
                    teams_created += 1

            # 2. Mock orders
            orders = _build_mock_orders()
            for o in orders:
                await conn.execute(
                    """
                    INSERT INTO mock_orders (order_id, customer_name, status, total_inr, delivered_at, items, refund_status)
                    VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
                    ON CONFLICT (order_id) DO NOTHING
                    """,
                    o["order_id"],
                    o["customer_name"],
                    o["status"],
                    o["total_inr"],
                    o["delivered_at"],
                    json.dumps(o["items"]),
                    o["refund_status"],
                )

            # 3. Prompt + v1 + v2 (never overwrite active_version_id if already set)
            prompt_id = await conn.fetchval("SELECT id FROM prompts WHERE name = $1", DEMO_PROMPT_NAME)
            if prompt_id is None:
                prompt_id = await conn.fetchval(
                    """
                    INSERT INTO prompts (name, description)
                    VALUES ($1, $2)
                    RETURNING id
                    """,
                    DEMO_PROMPT_NAME,
                    "System prompt for Tomato refund policy assistance and agent responses.",
                )

            v1_id = await conn.fetchval(
                "SELECT id FROM prompt_versions WHERE prompt_id = $1 AND version = 1",
                prompt_id,
            )
            if v1_id is None:
                v1_id = await conn.fetchval(
                    """
                    INSERT INTO prompt_versions (prompt_id, version, template, variables, model)
                    VALUES ($1, 1, $2, $3::jsonb, $4)
                    RETURNING id
                    """,
                    prompt_id,
                    DEMO_PROMPT_V1,
                    json.dumps(["order_id", "customer_name", "policy_days"]),
                    settings.gemini_default_model,
                )

            v2_id = await conn.fetchval(
                "SELECT id FROM prompt_versions WHERE prompt_id = $1 AND version = 2",
                prompt_id,
            )
            if v2_id is None:
                await conn.fetchval(
                    """
                    INSERT INTO prompt_versions (prompt_id, version, template, variables, model)
                    VALUES ($1, 2, $2, $3::jsonb, $4)
                    RETURNING id
                    """,
                    prompt_id,
                    DEMO_PROMPT_V2,
                    json.dumps(["order_id", "customer_name", "policy_days"]),
                    settings.groq_fast_model,
                )

            await conn.execute(
                """
                UPDATE prompts
                SET active_version_id = $2
                WHERE id = $1 AND active_version_id IS NULL
                """,
                prompt_id,
                v1_id,
            )

            # 4. Eval dataset
            dataset_id = await conn.fetchval("SELECT id FROM eval_datasets WHERE name = $1 LIMIT 1", DEMO_DATASET_NAME)
            if dataset_id is None:
                await conn.execute(
                    """
                    INSERT INTO eval_datasets (name, items)
                    VALUES ($1, $2::jsonb)
                    """,
                    DEMO_DATASET_NAME,
                    json.dumps(DEMO_EVAL_ITEMS),
                )

        order_count = await conn.fetchval("SELECT COUNT(*) FROM mock_orders")
        prompt_count = await conn.fetchval("SELECT COUNT(*) FROM prompts WHERE name = $1", DEMO_PROMPT_NAME)
        version_count = await conn.fetchval(
            "SELECT COUNT(*) FROM prompt_versions pv JOIN prompts p ON p.id = pv.prompt_id WHERE p.name = $1",
            DEMO_PROMPT_NAME,
        )
        dataset_count = await conn.fetchval("SELECT COUNT(*) FROM eval_datasets WHERE name = $1", DEMO_DATASET_NAME)
        print(
            f"Demo seed complete. teams_created={teams_created}, mock_orders={order_count}, "
            f"demo_prompts={prompt_count}, versions={version_count}, demo_datasets={dataset_count}"
        )
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(seed_demo())


if __name__ == "__main__":
    main()
