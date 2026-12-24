"use client";

import { useCallback, useEffect, useState } from "react";
import { Bot, ChevronDown, ChevronRight, RefreshCw, Send, Wrench } from "lucide-react";
import { AgentResponse, api, MockOrder } from "@/lib/api";

const QUICK_PROMPTS = [
  { label: "Refund ORD-1001", orderId: "ORD-1001", text: "Please refund order ORD-1001." },
  { label: "Damaged ORD-1002", orderId: "ORD-1002", text: "My order ORD-1002 arrived damaged, refund please." },
  { label: "Past Window ORD-1004", orderId: "ORD-1004", text: "Can I get a refund for ORD-1004?" },
  { label: "PII Redaction Demo", orderId: "ORD-1001", text: "Check ORD-1001, my phone is 9876543210." },
];

interface ChatEntry {
  id: number;
  userText: string;
  response: AgentResponse;
}

export default function AgentTab() {
  const [orders, setOrders] = useState<MockOrder[]>([]);
  const [message, setMessage] = useState("");
  const [orderId, setOrderId] = useState("ORD-1001");
  const [history, setHistory] = useState<ChatEntry[]>([]);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadOrders = useCallback(async () => {
    try {
      const res = await api.orders();
      setOrders(res.orders || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load orders");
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

  const refundBadge = (status: string) =>
    status === "refunded"
      ? "bg-emerald-500/15 text-emerald-300"
      : "bg-slate-800 text-slate-400";

  const orderStatusBadge = (status: string) => {
    if (status === "damaged" || status === "missing_item") return "bg-amber-500/15 text-amber-300";
    if (status === "cancelled") return "bg-rose-500/15 text-rose-300";
    return "bg-sky-500/15 text-sky-300";
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-white">Refund Agent Sandbox</h1>
        <p className="text-sm text-slate-400">
          Every LLM call goes strictly through <code className="font-mono text-slate-300">POST /v1/chat/completions</code> with PII redaction, routing & traces.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Left: Interactive Agent Chat */}
        <div className="console-card flex flex-col p-5 xl:col-span-7">
          <div className="flex flex-wrap gap-2">
            {QUICK_PROMPTS.map((qp) => (
              <button
                key={qp.label}
                disabled={sending}
                onClick={() => {
                  setOrderId(qp.orderId);
                  sendMessage(qp.text, qp.orderId);
                }}
                className="rounded-full border border-slate-700 bg-slate-800/80 px-3 py-1 text-xs text-slate-200 transition hover:border-rose-500/50 hover:text-white disabled:opacity-50"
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
            className="mt-4 flex flex-wrap gap-2"
          >
            <input
              value={orderId}
              onChange={(e) => setOrderId(e.target.value)}
              placeholder="ORD-1001"
              className="console-input w-28 font-mono text-xs"
            />
            <input
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="Ask Tomato refund agent…"
              className="console-input flex-1"
            />
            <button type="submit" disabled={sending || !message.trim()} className="console-btn-primary">
              <Send className="h-4 w-4" />
              {sending ? "Running…" : "Send"}
            </button>
          </form>

          {error && (
            <div className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="mt-5 max-h-[520px] space-y-4 overflow-y-auto pr-1">
            {history.map((entry) => {
              const isOpen = Boolean(expanded[entry.id]);
              return (
                <div key={entry.id} className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
                  <div className="text-xs font-medium text-slate-400">Customer</div>
                  <div className="mt-1 text-sm text-slate-100">{entry.userText}</div>

                  <div className="mt-3 flex items-center gap-2 text-xs font-medium text-emerald-300">
                    <Bot className="h-3.5 w-3.5" />
                    <span>Refund Agent ({entry.response.turns} turns)</span>
                    {entry.response.order_updated && (
                      <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                        ORDER REFUNDED
                      </span>
                    )}
                  </div>
                  <div className="mt-1 whitespace-pre-wrap text-sm text-slate-200">
                    {entry.response.reply}
                  </div>

                  <button
                    onClick={() => setExpanded((p) => ({ ...p, [entry.id]: !isOpen }))}
                    className="mt-3 inline-flex items-center gap-1.5 text-xs text-sky-300 hover:text-sky-200"
                  >
                    {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                    <Wrench className="h-3.5 w-3.5" />
                    <span>
                      {entry.response.tool_calls.length} tool call(s) · {entry.response.gateway_traces.length} trace(s)
                    </span>
                  </button>

                  {isOpen && (
                    <div className="mt-3 space-y-2 border-t border-slate-800 pt-3">
                      {entry.response.tool_calls.map((tc, idx) => (
                        <div key={idx} className="rounded-lg border border-slate-800 bg-slate-900/90 p-2.5">
                          <div className="font-mono text-xs font-semibold text-amber-300">
                            {tc.tool}({JSON.stringify(tc.arguments)})
                          </div>
                          <pre className="mt-1 overflow-x-auto font-mono text-[11px] text-slate-400">
                            {JSON.stringify(tc.result, null, 2)}
                          </pre>
                        </div>
                      ))}
                      {entry.response.gateway_traces.length > 0 && (
                        <div className="text-[11px] text-slate-400">
                          <div className="mb-1 font-medium text-slate-300">Recent Agent Gateway Traces</div>
                          <div className="space-y-1 font-mono">
                            {entry.response.gateway_traces.slice(0, 4).map((tr) => (
                              <div key={tr.id} className="flex flex-wrap gap-2 text-[10px]">
                                <span className="text-emerald-300">{tr.status_code}</span>
                                <span className="text-slate-200">{tr.provider}/{tr.model_used}</span>
                                <span>{tr.total_tokens} tok</span>
                                <span>₹{tr.cost_inr.toFixed(6)}</span>
                                <span className="text-sky-300">{tr.latency_ms}ms</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
            {history.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-800 py-14 text-center text-xs text-slate-500">
                Click a quick prompt above to run the Refund Agent live against Neon orders.
              </div>
            )}
          </div>
        </div>

        {/* Right: Live Mock Orders */}
        <div className="console-card overflow-hidden xl:col-span-5">
          <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h2 className="text-sm font-semibold text-white">Live Mock Orders</h2>
              <p className="text-xs text-slate-400">Auto-refreshes after every agent turn</p>
            </div>
            <button onClick={loadOrders} className="console-btn-secondary px-2.5 py-1.5 text-xs">
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400">
                <tr>
                  <th className="px-4 py-3 font-medium">Order</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Total</th>
                  <th className="px-4 py-3 font-medium">Refund</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {orders.map((o) => (
                  <tr key={o.order_id} className="hover:bg-slate-800/30">
                    <td className="px-4 py-3">
                      <div className="font-mono font-medium text-white">{o.order_id}</div>
                      <div className="text-[11px] text-slate-500">{o.customer_name}</div>
                    </td>
                    <td className="px-4 py-3">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${orderStatusBadge(o.status)}`}>
                        {o.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">₹{o.total_inr.toFixed(0)}</td>
                    <td className="px-4 py-3">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${refundBadge(o.refund_status)}`}>
                        {o.refund_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
