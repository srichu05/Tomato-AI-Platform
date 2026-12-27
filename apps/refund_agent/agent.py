"""M8 Tomato Refund-Resolution Reference Agent.

Talks to LLMs STRICTLY through Tomato Gateway's POST /v1/chat/completions
so every request inherits PII redaction, routing, fallbacks, budgets, and M7 traces.
"""

from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

REFUND_POLICY_DAYS = 7

DEFAULT_SYSTEM_PROMPT = (
    "You are Tomato's helpful refund-resolution assistant. "
    "Always call get_order and check_refund_eligibility before promising or issuing a refund. "
    "Only call issue_refund if the order is eligible. Give a clear, polite final answer."
)

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Look up a Tomato order by its order_id from the orders database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order identifier, e.g. ORD-1001"}
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_refund_eligibility",
            "description": "Check whether an order is eligible for a refund under Tomato's 7-day policy.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order identifier, e.g. ORD-1001"}
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "issue_refund",
            "description": "Issue a full refund for an eligible order and mark it refunded.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order identifier, e.g. ORD-1001"},
                    "reason": {"type": "string", "description": "Brief reason for issuing the refund"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
]


def _evaluate_eligibility(order: Dict[str, Any]) -> Dict[str, Any]:
    status = str(order.get("status") or "").lower()
    refund_status = str(order.get("refund_status") or "none").lower()

    if refund_status == "refunded":
        return {"eligible": False, "reason": "Order has already been refunded."}
    if status == "cancelled":
        return {"eligible": False, "reason": "Cancelled orders are not eligible for a delivery refund."}
    if status in ("damaged", "missing_item"):
        return {"eligible": True, "reason": f"Order reported as '{status}' qualifies for a full refund."}
    if status == "delivered":
        delivered_at = order.get("delivered_at")
        if delivered_at is None:
            return {"eligible": False, "reason": "Delivery timestamp unavailable."}
        if isinstance(delivered_at, str):
            delivered_at = datetime.fromisoformat(delivered_at.replace("Z", "+00:00"))
        if delivered_at.tzinfo is None:
            delivered_at = delivered_at.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - delivered_at).days
        if age_days <= REFUND_POLICY_DAYS:
            return {
                "eligible": True,
                "reason": f"Delivered {age_days} day(s) ago (within {REFUND_POLICY_DAYS}-day refund window).",
            }
        return {
            "eligible": False,
            "reason": f"Delivered {age_days} day(s) ago (exceeds {REFUND_POLICY_DAYS}-day refund window).",
        }
    return {"eligible": False, "reason": f"Order status '{status}' is not eligible for refund."}


async def tool_get_order(order_id: str, db_pool: Any) -> Dict[str, Any]:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT order_id, customer_name, status, total_inr, delivered_at, items, refund_status
            FROM mock_orders
            WHERE order_id = $1
            """,
            order_id.strip().upper(),
        )
    if row is None:
        return {"found": False, "error": f"Order {order_id} not found."}
    items = row["items"]
    if isinstance(items, str):
        items = json.loads(items)
    return {
        "found": True,
        "order_id": row["order_id"],
        "customer_name": row["customer_name"],
        "status": row["status"],
        "total_inr": float(row["total_inr"]),
        "delivered_at": row["delivered_at"].isoformat() if row["delivered_at"] else None,
        "items": items,
        "refund_status": row["refund_status"],
    }


async def tool_check_refund_eligibility(order_id: str, db_pool: Any) -> Dict[str, Any]:
    order = await tool_get_order(order_id, db_pool)
    if not order.get("found"):
        return {"order_id": order_id, "eligible": False, "reason": order.get("error", "Order not found.")}
    decision = _evaluate_eligibility(order)
    return {"order_id": order["order_id"], **decision, "total_inr": order["total_inr"]}


async def tool_issue_refund(order_id: str, reason: str, db_pool: Any) -> Dict[str, Any]:
    clean_id = order_id.strip().upper()
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT order_id, customer_name, status, total_inr, delivered_at, refund_status
                FROM mock_orders
                WHERE order_id = $1
                FOR UPDATE
                """,
                clean_id,
            )
            if row is None:
                return {"refunded": False, "order_id": clean_id, "reason": "Order not found."}
            decision = _evaluate_eligibility(dict(row))
            if not decision["eligible"]:
                return {"refunded": False, "order_id": clean_id, "reason": decision["reason"]}
            await conn.execute(
                "UPDATE mock_orders SET refund_status = 'refunded' WHERE order_id = $1",
                clean_id,
            )
            return {
                "refunded": True,
                "order_id": clean_id,
                "amount_inr": float(row["total_inr"]),
                "reason": reason or decision["reason"],
            }


async def _dispatch_tool(name: str, args: Dict[str, Any], db_pool: Any) -> Dict[str, Any]:
    if name == "get_order":
        return await tool_get_order(str(args.get("order_id", "")), db_pool)
    if name == "check_refund_eligibility":
        return await tool_check_refund_eligibility(str(args.get("order_id", "")), db_pool)
    if name == "issue_refund":
        return await tool_issue_refund(
            str(args.get("order_id", "")),
            str(args.get("reason", "Eligible refund request")),
            db_pool,
        )
    return {"error": f"Unknown tool: {name}"}


async def run_refund_agent(
    message: str,
    api_key: str,
    http_client: httpx.AsyncClient,
    db_pool: Any,
    gateway_base_url: str = "http://gateway.internal/v1",
    order_id: Optional[str] = None,
    model: str = "auto",
    max_turns: int = 5,
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """Run bounded multi-step tool-calling loop strictly via POST /v1/chat/completions."""
    user_text = message.strip()
    if order_id and order_id.strip().upper() not in user_text.upper():
        user_text = f"[Order ID: {order_id.strip().upper()}] {user_text}"

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt or DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]

    endpoint = f"{gateway_base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    tool_trace: List[Dict[str, Any]] = []
    order_updated = False
    turns = 0
    final_reply = ""

    for _ in range(max_turns):
        turns += 1
        resp = await http_client.post(
            endpoint,
            headers=headers,
            json={
                "model": model,
                "messages": messages,
                "tools": TOOL_SCHEMAS,
                "tool_choice": "auto",
                "temperature": 0.0,
            },
            timeout=30.0,
        )
        if resp.status_code == 400 and model != "gemini-3.5-flash-lite":
            logger.warning("Refund agent got HTTP 400 on model=%s; retrying once on gemini-3.5-flash-lite.", model)
            resp = await http_client.post(
                endpoint,
                headers=headers,
                json={
                    "model": "gemini-3.5-flash-lite",
                    "messages": messages,
                    "tools": TOOL_SCHEMAS,
                    "tool_choice": "auto",
                    "temperature": 0.0,
                },
                timeout=30.0,
            )
        if resp.status_code >= 400:
            logger.warning("Refund agent gateway call returned HTTP %s", resp.status_code)
            final_reply = f"Unable to complete request right now (gateway HTTP {resp.status_code})."
            break

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            break
        assistant_msg = choices[0].get("message") or {}
        tool_calls = assistant_msg.get("tool_calls") or []

        if not tool_calls:
            final_reply = str(assistant_msg.get("content") or "").strip()
            break

        # Strip provider-specific keys (e.g. reasoning/refusal/extra_content) so
        # multi-turn tool replay stays strictly OpenAI-compatible across providers.
        sanitized_tool_calls: List[Dict[str, Any]] = []
        call_records: List[tuple] = []
        for tc in tool_calls:
            fn = tc.get("function") or {}
            fn_name = str(fn.get("name") or "")
            raw_args = fn.get("arguments")
            if isinstance(raw_args, str):
                args_str = raw_args or "{}"
                try:
                    parsed_args = json.loads(args_str)
                except Exception:
                    parsed_args = {}
            else:
                parsed_args = dict(raw_args or {})
                args_str = json.dumps(parsed_args, ensure_ascii=False)
            call_id = str(tc.get("id") or f"call_{fn_name}")
            sanitized_tool_calls.append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": fn_name, "arguments": args_str},
                }
            )
            call_records.append((call_id, fn_name, parsed_args))

        messages.append(
            {
                "role": "assistant",
                "content": str(assistant_msg.get("content") or ""),
                "tool_calls": sanitized_tool_calls,
            }
        )

        for call_id, fn_name, parsed_args in call_records:
            result = await _dispatch_tool(fn_name, parsed_args, db_pool)
            if fn_name == "issue_refund" and result.get("refunded") is True:
                order_updated = True

            tool_trace.append({"tool": fn_name, "arguments": parsed_args, "result": result})
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": fn_name,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    if not final_reply:
        final_reply = "Refund review completed."

    return {
        "reply": final_reply,
        "tool_calls": tool_trace,
        "order_updated": order_updated,
        "turns": turns,
    }
