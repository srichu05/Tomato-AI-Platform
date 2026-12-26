"use client";

import { useCallback, useEffect, useState } from "react";
import { AgentResponse, api, MockOrder } from "@/lib/api";
import { LedgerNotice, SectionHeader } from "./ui";

const QUICK_PROMPTS = [
  { label: "Refund ORD-1001", orderId: "ORD-1001", text: "Please refund order ORD-1001." },
  {
    label: "Damaged ORD-1002",
    orderId: "ORD-1002",
    text: "My order ORD-1002 arrived damaged, refund please.",
  },
  {
    label: "Past Window ORD-1004",
    orderId: "ORD-1004",
    text: "Can I get a refund for ORD-1004?",
  },
  {
    label: "PII Redaction Demo",
    orderId: "ORD-1001",
    text: "Check ORD-1001, my phone is 9876543210.",
  },
];

interface ChatEntry {
  id: number;
  userText: string;
  response: AgentResponse;
}

function orderBadgeClass(status: string): string {
  if (status === "damaged" || status === "missing_item") return "badge-warn";
  if (status === "cancelled") return "badge-err";
  return "badge-neutral";
}

export default function AgentTab() {
  const [orders, setOrders] = useState<MockOrder[]>([]);
  const [message, setMessage] = useState("");
  const [orderId, setOrderId] = useState("ORD-1001");
  const [history, setHistory] = useState<ChatEntry[]>([]);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [sending, setSending] = useState(false);
  const [loadingOrders, setLoadingOrders] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadOrders = useCallback(async () => {
    setLoadingOrders(true);
    try {
      const res = await api.orders();
      setOrders(res.orders || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load orders");
    } finally {
      setLoadingOrders(false);
    }
  }, []);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  const sendMessage = async (text: string, oid?: string) => {
    if (!text.trim() || sending) return;
    setSending(true);
    setError(null);
    try {
      const res = await api.runRefundAgent({ message: text, order_id: oid || orderId || undefined });
      const entryId = Date.now();
      setHistory((prev) => [{ id: entryId, userText: text, response: res }, ...prev]);
      setExpanded((prev) => ({ ...prev, [entryId]: true }));
      setMessage("");
      await loadOrders();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Agent request failed");
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-8">
      <SectionHeader
        eyebrow="04 / Reference Agent"
        title="Refund Agent"
        description={
          <>
            Every LLM turn executes strictly through{" "}
            <code className="font-mono text-[12px] text-[#111111]">POST /v1/chat/completions</code>{" "}
            with PII redaction, tool calls, and live Neon order mutations.
          </>
        }
      />

      {error && <LedgerNotice variant="err">{error}</LedgerNotice>}

      <section className="ledger-panel grid grid-cols-1 divide-y divide-[#E2DFD7] border-t-2 border-t-[#111111] xl:grid-cols-12 xl:divide-x xl:divide-y-0">
        {/* Left: Conversation Transcript */}
        <div className="flex flex-col p-6 xl:col-span-7">
          <div className="ledger-eyebrow mb-2.5">Quick Scenarios</div>
          <div className="flex flex-wrap gap-2">
            {QUICK_PROMPTS.map((qp) => (
              <button
                key={qp.label}
                type="button"
                disabled={sending}
                onClick={() => {
                  setOrderId(qp.orderId);
                  sendMessage(qp.text, qp.orderId);
                }}
                className="ledger-btn-subtle py-1.5 text-[10px]"
              >
                {qp.label}
              </button>
            ))}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage(message, orderId);
            }}
            className="mt-5 flex flex-wrap gap-2 border-t border-[#E2DFD7] pt-5"
          >
            <input
              value={orderId}
              onChange={(e) => setOrderId(e.target.value)}
              placeholder="ORD-1001"
              aria-label="Order ID"
              className="ledger-input w-28 font-mono text-[12px]"
            />
            <input
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="Send a refund request to the agent…"
              aria-label="Message"
              className="ledger-input min-w-[200px] flex-1"
            />
            <button
              type="submit"
              disabled={sending || !message.trim()}
              className="ledger-btn-accent"
            >
              {sending ? "Running…" : "Send"}
            </button>
          </form>

          <div className="mt-6 max-h-[540px] space-y-4 overflow-y-auto pr-1">
            {history.map((entry) => {
              const isOpen = Boolean(expanded[entry.id]);
              return (
                <article
                  key={entry.id}
                  className="border border-[#E2DFD7] bg-[#FAF9F6]"
                >
                  <div className="border-b border-[#E2DFD7] bg-white px-4 py-3">
                    <div className="ledger-eyebrow">Customer</div>
                    <div className="mt-1 text-[13px] text-[#111111]">{entry.userText}</div>
                  </div>
                  <div className="px-4 py-3.5">
                    <div className="flex flex-wrap items-center gap-2.5">
                      <span className="ledger-eyebrow text-[#111111]">
                        Refund Agent · {entry.response.turns} turns
                      </span>
                      {entry.response.order_updated && (
                        <span className="badge-ok">ORDER REFUNDED</span>
                      )}
                    </div>
                    <div className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-[#111111]">
                      {entry.response.reply}
                    </div>

                    <button
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => setExpanded((p) => ({ ...p, [entry.id]: !isOpen }))}
                      className="mt-3 font-mono text-[11px] uppercase tracking-[0.06em] text-[#52524E] underline decoration-[#E2DFD7] underline-offset-4 hover:text-[#111111] hover:decoration-[#111111]"
                    >
                      {isOpen ? "▾ Hide" : "▸ Inspect"} {entry.response.tool_calls.length} Tool
                      Call(s) · {entry.response.gateway_traces.length} Trace(s)
                    </button>

                    {isOpen && (
                      <div className="mt-3 space-y-3 border-t border-[#E2DFD7] pt-3">
                        {entry.response.tool_calls.map((tc, idx) => (
                          <div key={idx} className="border border-[#E2DFD7] bg-white p-3">
                            <div className="font-mono text-[11px] font-semibold text-[#B45309]">
                              {tc.tool}({JSON.stringify(tc.arguments)})
                            </div>
                            <pre className="mt-2 overflow-x-auto font-mono text-[11px] leading-relaxed text-[#52524E]">
                              {JSON.stringify(tc.result, null, 2)}
                            </pre>
                          </div>
                        ))}
                        {entry.response.gateway_traces.length > 0 && (
                          <div>
                            <div className="ledger-eyebrow mb-1.5">Gateway Traces</div>
                            <div className="divide-y divide-[#E2DFD7] border border-[#E2DFD7] bg-white font-mono text-[11px]">
                              {entry.response.gateway_traces.slice(0, 4).map((tr) => (
                                <div
                                  key={tr.id}
                                  className="flex flex-wrap items-center justify-between gap-3 px-3 py-2 tabular-nums"
                                >
                                  <div className="flex items-center gap-2">
                                    <span className={tr.status_code < 400 ? "badge-ok" : "badge-err"}>
                                      {tr.status_code}
                                    </span>
                                    <span className="font-semibold text-[#111111]">
                                      {tr.provider}/{tr.model_used}
                                    </span>
                                  </div>
                                  <div className="flex items-center gap-3 text-[10px] text-[#52524E]">
                                    <span>{tr.total_tokens} TOK</span>
                                    <span>₹{tr.cost_inr.toFixed(6)}</span>
                                    <span className="font-semibold text-[#111111]">
                                      {tr.latency_ms} MS
                                    </span>
                                  </div>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </article>
              );
            })}
            {history.length === 0 && (
              <div className="border border-dashed border-[#E2DFD7] px-4 py-14 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]">
                Select a quick scenario above to run the refund agent against Neon orders
              </div>
            )}
          </div>
        </div>

        {/* Right: Live Mock Orders Ledger */}
        <div className="flex flex-col xl:col-span-5">
          <div className="flex items-end justify-between border-b border-[#E2DFD7] px-6 py-4">
            <div>
              <div className="ledger-eyebrow">Database State</div>
              <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
                mock_orders
              </h2>
            </div>
            <button
              type="button"
              onClick={loadOrders}
              disabled={loadingOrders}
              className="ledger-btn-subtle"
            >
              {loadingOrders ? "Sync…" : "Refresh"}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead className="border-b border-[#111111] bg-[#F6F5F1]">
                <tr className="ledger-eyebrow">
                  <th className="px-6 py-2.5 font-medium">Order</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 text-right font-medium">Total</th>
                  <th className="px-6 py-2.5 font-medium">Refund</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2DFD7] font-mono text-[12px]">
                {orders.map((o) => {
                  const active = orderId === o.order_id;
                  return (
                    <tr
                      key={o.order_id}
                      onClick={() => setOrderId(o.order_id)}
                      className={`cursor-pointer transition-colors ${
                        active ? "bg-[#EFECE4]" : "hover:bg-[#F6F5F1]"
                      }`}
                    >
                      <td className="relative px-6 py-3">
                        {active && (
                          <span
                            className="absolute bottom-0 left-0 top-0 w-[2px] bg-[#D9381E]"
                            aria-hidden="true"
                          />
                        )}
                        <div className="font-semibold text-[#111111] whitespace-nowrap">
                          {o.order_id}
                        </div>
                        <div className="font-sans text-[11px] text-[#52524E]">
                          {o.customer_name}
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        <span className={orderBadgeClass(o.status)}>{o.status}</span>
                      </td>
                      <td className="mono-num px-3 py-3 text-right font-semibold text-[#111111]">
                        ₹{o.total_inr.toFixed(0)}
                      </td>
                      <td className="px-6 py-3">
                        <span
                          className={o.refund_status === "refunded" ? "badge-ok" : "badge-neutral"}
                        >
                          {o.refund_status}
                        </span>
                      </td>
                    </tr>
                  );
                })}
                {orders.length === 0 && (
                  <tr>
                    <td
                      colSpan={4}
                      className="px-6 py-10 text-center text-[11px] uppercase tracking-[0.08em] text-[#8A8880]"
                    >
                      No orders found
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
  );
}
