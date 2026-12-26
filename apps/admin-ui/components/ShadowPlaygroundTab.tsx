"use client";

import { useCallback, useEffect, useState } from "react";
import { api, GatewayTestResult, ShadowReport } from "@/lib/api";
import {
  LedgerNotice,
  MenuSelect,
  SectionHeader,
  SegmentedControl,
  ToggleSwitch,
} from "./ui";

const MODEL_OPTIONS = [
  { value: "auto", label: "auto", meta: "policy" },
  { value: "openai/gpt-oss-20b", label: "openai/gpt-oss-20b", meta: "groq" },
  { value: "openai/gpt-oss-120b", label: "openai/gpt-oss-120b", meta: "groq" },
  { value: "gemini-3.5-flash-lite", label: "gemini-3.5-flash-lite", meta: "gemini" },
];

const CHAOS_OPTIONS = [
  { value: "", label: "Healthy" },
  { value: "groq", label: "Fail Groq" },
  { value: "gemini", label: "Fail Gemini" },
];

const SHADOW_MODEL_OPTIONS = [
  { value: "", label: "Disabled" },
  { value: "groq:openai/gpt-oss-120b", label: "groq:openai/gpt-oss-120b" },
  { value: "groq:openai/gpt-oss-20b", label: "groq:openai/gpt-oss-20b" },
  { value: "gemini:gemini-3.5-flash-lite", label: "gemini:gemini-3.5-flash-lite" },
];

export default function ShadowPlaygroundTab() {
  const [report, setReport] = useState<ShadowReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshingReport, setRefreshingReport] = useState(false);

  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("auto");
  const [chaosProvider, setChaosProvider] = useState("");
  const [shadowModel, setShadowModel] = useState("");
  const [temperature, setTemperature] = useState("0");
  const [cacheBypass, setCacheBypass] = useState(false);
  const [prompt, setPrompt] = useState(
    "Reply with one sentence describing Tomato AI Platform. My phone is 9876543210."
  );
  const [testing, setTesting] = useState(false);
  const [minting, setMinting] = useState(false);
  const [result, setResult] = useState<GatewayTestResult | null>(null);
  const [copiedBody, setCopiedBody] = useState(false);

  const loadReport = useCallback(async () => {
    setRefreshingReport(true);
    try {
      const res = await api.shadowReport(24);
      setReport(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load shadow report");
    } finally {
      setRefreshingReport(false);
    }
  }, []);

  useEffect(() => {
    loadReport();
  }, [loadReport]);

  const handleMintKey = async () => {
    setMinting(true);
    setError(null);
    try {
      const res = await api.mintEvalKey({ rpm: 30, budget_inr: 25.0 });
      setApiKey(res.api_key);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mint eval key");
    } finally {
      setMinting(false);
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!apiKey.trim()) {
      setError("Mint an eval key or paste an existing tm_... API key first.");
      return;
    }
    setTesting(true);
    setError(null);
    try {
      const res = await api.testGateway({
        apiKey,
        model,
        prompt,
        temperature: Number(temperature) || 0,
        chaosProvider,
        shadowModel,
        cacheBypass,
      });
      setResult(res);
      setTimeout(loadReport, 1500);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gateway call failed");
    } finally {
      setTesting(false);
    }
  };

  const formattedBody = result
    ? typeof result.body === "string"
      ? result.body
      : JSON.stringify(result.body, null, 2)
    : "";

  const copyResponse = async () => {
    if (!formattedBody) return;
    await navigator.clipboard.writeText(formattedBody);
    setCopiedBody(true);
    setTimeout(() => setCopiedBody(false), 1600);
  };

  const buckets = [
    { label: "Primary Traffic", badge: "badge-ok", tag: "LIVE", data: report?.primary },
    { label: "Shadow Traffic (Candidate)", badge: "badge-neutral", tag: "SHADOW", data: report?.shadow },
  ];

  return (
    <div className="space-y-8">
      <SectionHeader
        eyebrow="05 / Chaos & Shadow Lab"
        title="Playground & Shadow"
        description="Compare primary vs shadow candidate traffic and fire live requests with X-Tomato-Chaos failover, shadow mirroring, and PII redaction."
        actions={
          <button
            type="button"
            onClick={loadReport}
            disabled={refreshingReport}
            className="ledger-btn-secondary"
          >
            {refreshingReport ? "Refreshing…" : "Refresh Report"}
          </button>
        }
      />

      {error && <LedgerNotice variant="err">{error}</LedgerNotice>}

      {/* Ruled Shadow Comparison Ledger */}
      <section className="ledger-panel border-t-2 border-t-[#111111]">
        <div className="grid grid-cols-1 divide-y divide-[#E2DFD7] md:grid-cols-2 md:divide-x md:divide-y-0">
          {buckets.map((bucket) => (
            <div key={bucket.label} className="p-6">
              <div className="flex items-center justify-between gap-2 border-b border-[#E2DFD7] pb-3">
                <span className="ledger-eyebrow text-[#111111]">{bucket.label}</span>
                <span className={bucket.badge}>{bucket.tag}</span>
              </div>
              <div className="mt-5 grid grid-cols-2 gap-x-6 gap-y-5">
                <div>
                  <div className="ledger-eyebrow">Requests</div>
                  <div className="metric-hero mt-1 text-[32px] font-semibold leading-none text-[#111111]">
                    {(bucket.data?.count ?? 0).toLocaleString()}
                  </div>
                </div>
                <div>
                  <div className="ledger-eyebrow">Error Rate</div>
                  <div
                    className={`metric-hero mt-1 text-[32px] font-semibold leading-none ${
                      (bucket.data?.error_rate ?? 0) > 0.05 ? "text-[#B91C1C]" : "text-[#111111]"
                    }`}
                  >
                    {((bucket.data?.error_rate ?? 0) * 100).toFixed(1)}%
                  </div>
                </div>
                <div>
                  <div className="ledger-eyebrow">Avg / p95 ms</div>
                  <div className="mono-num mt-1 text-[14px] font-semibold text-[#111111]">
                    {Math.round(bucket.data?.avg_latency_ms ?? 0)} /{" "}
                    {Math.round(bucket.data?.p95_latency_ms ?? 0)} ms
                  </div>
                </div>
                <div>
                  <div className="ledger-eyebrow">Avg Cost ₹</div>
                  <div className="mono-num mt-1 text-[14px] font-semibold text-[#111111]">
                    ₹{(bucket.data?.avg_cost_inr ?? 0).toFixed(6)}
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>

        {report && report.by_model.length > 0 && (
          <div className="overflow-x-auto border-t border-[#E2DFD7]">
            <table className="w-full text-left">
              <thead className="border-b border-[#111111] bg-[#F6F5F1]">
                <tr className="ledger-eyebrow">
                  <th className="px-6 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Provider / Model</th>
                  <th className="px-4 py-2.5 text-right font-medium">Count</th>
                  <th className="px-4 py-2.5 text-right font-medium">Avg / p95 ms</th>
                  <th className="px-4 py-2.5 text-right font-medium">Avg Cost ₹</th>
                  <th className="px-6 py-2.5 text-right font-medium">Error Rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2DFD7] font-mono text-[12px]">
                {report.by_model.map((row, idx) => (
                  <tr key={idx} className="transition-colors hover:bg-[#F6F5F1]">
                    <td className="px-6 py-3">
                      <span className={row.is_shadow ? "badge-neutral" : "badge-ok"}>
                        {row.is_shadow ? "SHADOW" : "PRIMARY"}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-semibold text-[#111111]">
                      {row.provider}/{row.model_used}
                    </td>
                    <td className="mono-num px-4 py-3 text-right text-[#111111]">
                      {row.count.toLocaleString()}
                    </td>
                    <td className="mono-num px-4 py-3 text-right text-[#52524E]">
                      {Math.round(row.avg_latency_ms)} / {Math.round(row.p95_latency_ms)}
                    </td>
                    <td className="mono-num px-4 py-3 text-right text-[#111111]">
                      ₹{row.avg_cost_inr.toFixed(6)}
                    </td>
                    <td className="mono-num px-6 py-3 text-right text-[#52524E]">
                      {(row.error_rate * 100).toFixed(1)}%
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Interactive Live Gateway Tester */}
      <form
        onSubmit={handleSend}
        className="ledger-panel space-y-5 border-t-2 border-t-[#111111] p-6"
      >
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#E2DFD7] pb-4">
          <div>
            <div className="ledger-eyebrow">Data Plane Harness</div>
            <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
              Live Gateway Tester
            </h2>
            <p className="mt-0.5 font-mono text-[11px] text-[#8A8880]">
              POST /v1/chat/completions
            </p>
          </div>
          <button
            type="button"
            onClick={handleMintKey}
            disabled={minting}
            className="ledger-btn-secondary"
          >
            {minting ? "Minting…" : "+ Mint Eval Key"}
          </button>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="lg:col-span-6">
            <label htmlFor="pg-api-key" className="ledger-eyebrow mb-1.5 block">
              Bearer API Key (tm_...)
            </label>
            <input
              id="pg-api-key"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="Mint an eval key or paste tm_..."
              className="ledger-input w-full font-mono text-[12px]"
            />
          </div>
          <div className="lg:col-span-4">
            <span className="ledger-eyebrow mb-1.5 block">Model</span>
            <MenuSelect
              options={MODEL_OPTIONS}
              value={model}
              onChange={setModel}
              ariaLabel="Model"
            />
          </div>
          <div className="lg:col-span-2">
            <label htmlFor="pg-temp" className="ledger-eyebrow mb-1.5 block">
              Temperature
            </label>
            <input
              id="pg-temp"
              type="number"
              step="0.1"
              min="0"
              max="1.5"
              value={temperature}
              onChange={(e) => setTemperature(e.target.value)}
              className="ledger-input w-full font-mono text-[12px] tabular-nums"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-end">
          <div className="lg:col-span-4">
            <span className="ledger-eyebrow mb-1.5 block">X-Tomato-Chaos</span>
            <SegmentedControl
              options={CHAOS_OPTIONS}
              value={chaosProvider}
              onChange={setChaosProvider}
              ariaLabel="X-Tomato-Chaos provider failure"
              fullWidth
            />
          </div>
          <div className="lg:col-span-5">
            <span className="ledger-eyebrow mb-1.5 block">X-Tomato-Shadow-Model</span>
            <MenuSelect
              options={SHADOW_MODEL_OPTIONS}
              value={shadowModel}
              onChange={setShadowModel}
              ariaLabel="X-Tomato-Shadow-Model"
            />
          </div>
          <div className="pb-1.5 lg:col-span-3">
            <ToggleSwitch
              id="pg-cache-bypass"
              checked={cacheBypass}
              onChange={setCacheBypass}
              label="X-Tomato-Cache: bypass"
            />
          </div>
        </div>

        <div>
          <label htmlFor="pg-prompt" className="ledger-eyebrow mb-1.5 block">
            Prompt
          </label>
          <textarea
            id="pg-prompt"
            rows={3}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            className="ledger-input w-full leading-relaxed"
          />
        </div>

        <div className="flex items-center justify-end">
          <button type="submit" disabled={testing} className="ledger-btn-accent px-5 py-2.5">
            {testing ? "Calling Gateway…" : "Send Request"}
          </button>
        </div>

        {result && (
          <div className="border border-[#111111] bg-[#F6F5F1]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2DFD7] bg-white px-4 py-3">
              <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                <span className={result.status < 400 ? "badge-ok" : "badge-err"}>
                  HTTP {result.status}
                </span>
                <span className="badge-neutral tabular-nums">RTT {result.latencyClientMs} MS</span>
                {Object.entries(result.headers).map(([k, v]) => (
                  <span
                    key={k}
                    className="rounded-[2px] border border-[#E2DFD7] bg-[#F6F5F1] px-2 py-0.5 text-[10px] text-[#52524E] whitespace-nowrap"
                  >
                    {k}: <strong className="text-[#111111]">{v}</strong>
                  </span>
                ))}
              </div>
              <button
                type="button"
                onClick={copyResponse}
                className="ledger-btn-subtle py-1 text-[10px]"
              >
                {copiedBody ? "Copied" : "Copy JSON"}
              </button>
            </div>
            <pre className="max-h-80 overflow-auto p-4 font-mono text-[12px] leading-relaxed text-[#111111]">
              {formattedBody}
            </pre>
          </div>
        )}
      </form>
    </div>
  );
}
