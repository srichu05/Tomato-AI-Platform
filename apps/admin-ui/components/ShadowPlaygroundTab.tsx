"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound, Play, RefreshCw, Sparkles } from "lucide-react";
import { api, GatewayTestResult, ShadowReport } from "@/lib/api";

export default function ShadowPlaygroundTab() {
  const [report, setReport] = useState<ShadowReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("auto");
  const [chaosProvider, setChaosProvider] = useState("");
  const [shadowModel, setShadowModel] = useState("");
  const [temperature, setTemperature] = useState("0");
  const [cacheBypass, setCacheBypass] = useState(false);
  const [prompt, setPrompt] = useState("Reply with one sentence describing Tomato AI Platform. My phone is 9876543210.");
  const [testing, setTesting] = useState(false);
  const [minting, setMinting] = useState(false);
  const [result, setResult] = useState<GatewayTestResult | null>(null);

  const loadReport = useCallback(async () => {
    try {
      const res = await api.shadowReport(24);
      setReport(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load shadow report");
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
      setError("Mint a test key or paste an existing tm_... API key first.");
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

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">Shadow Traffic & Gateway Playground</h1>
          <p className="text-sm text-slate-400">
            Compare primary vs shadow candidates and test chaos fallback, semantic cache, and PII redaction live.
          </p>
        </div>
        <button onClick={loadReport} className="console-btn-secondary text-xs">
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh Report
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Shadow Comparison Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {[
          { label: "Primary Traffic", data: report?.primary, accent: "text-emerald-300" },
          { label: "Shadow Traffic (Candidate)", data: report?.shadow, accent: "text-indigo-300" },
        ].map((card) => (
          <div key={card.label} className="console-card p-5">
            <div className={`text-xs font-semibold uppercase tracking-wide ${card.accent}`}>{card.label}</div>
            <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div>
                <div className="text-[11px] text-slate-500">Requests</div>
                <div className="font-mono text-lg font-semibold text-white">{card.data?.count ?? 0}</div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500">Avg / p95</div>
                <div className="font-mono text-sm font-semibold text-sky-300">
                  {Math.round(card.data?.avg_latency_ms ?? 0)} / {Math.round(card.data?.p95_latency_ms ?? 0)} ms
                </div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500">Avg Cost</div>
                <div className="font-mono text-sm font-semibold text-slate-200">
                  ₹{(card.data?.avg_cost_inr ?? 0).toFixed(6)}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500">Error Rate</div>
                <div className="font-mono text-sm font-semibold text-slate-200">
                  {((card.data?.error_rate ?? 0) * 100).toFixed(1)}%
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Per-Model Shadow Breakdown */}
      {report && report.by_model.length > 0 && (
        <div className="console-card overflow-hidden">
          <div className="border-b border-slate-800 px-5 py-3 text-sm font-semibold text-white">
            Per-Model Comparison (24h)
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Provider / Model</th>
                  <th className="px-4 py-2.5 font-medium">Count</th>
                  <th className="px-4 py-2.5 font-medium">Avg / p95 ms</th>
                  <th className="px-4 py-2.5 font-medium">Avg Cost (₹)</th>
                  <th className="px-4 py-2.5 font-medium">Error Rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {report.by_model.map((row, idx) => (
                  <tr key={idx} className="hover:bg-slate-800/30">
                    <td className="px-4 py-2.5">
                      <span
                        className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                          row.is_shadow ? "bg-indigo-500/15 text-indigo-300" : "bg-emerald-500/15 text-emerald-300"
                        }`}
                      >
                        {row.is_shadow ? "SHADOW" : "PRIMARY"}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-200">
                      {row.provider}/{row.model_used}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-300">{row.count}</td>
                    <td className="px-4 py-2.5 font-mono text-sky-300">
                      {Math.round(row.avg_latency_ms)} / {Math.round(row.p95_latency_ms)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-200">₹{row.avg_cost_inr.toFixed(6)}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-300">{(row.error_rate * 100).toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Interactive Live Gateway Tester */}
      <form onSubmit={handleSend} className="console-card space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Sparkles className="h-4 w-4 text-rose-400" />
            Live Gateway Tester (<code className="font-mono text-xs text-slate-400">POST /v1/chat/completions</code>)
          </div>
          <button
            type="button"
            onClick={handleMintKey}
            disabled={minting}
            className="console-btn-secondary py-1.5 text-xs"
          >
            <KeyRound className="h-3.5 w-3.5" />
            {minting ? "Minting…" : "Mint Eval Key"}
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs text-slate-400">Bearer API Key (tm_...)</label>
            <input
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="Click 'Mint Eval Key' or paste tm_..."
              className="console-input w-full font-mono text-xs"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Model</label>
              <select value={model} onChange={(e) => setModel(e.target.value)} className="console-input w-full font-mono text-xs">
                <option value="auto">auto</option>
                <option value="openai/gpt-oss-20b">openai/gpt-oss-20b</option>
                <option value="openai/gpt-oss-120b">openai/gpt-oss-120b</option>
                <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Temperature</label>
              <input
                type="number"
                step="0.1"
                min="0"
                max="1.5"
                value={temperature}
                onChange={(e) => setTemperature(e.target.value)}
                className="console-input w-full font-mono text-xs"
              />
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs text-slate-400">X-Tomato-Chaos</label>
            <select value={chaosProvider} onChange={(e) => setChaosProvider(e.target.value)} className="console-input w-full font-mono text-xs">
              <option value="">None (Healthy)</option>
              <option value="groq">fail-provider=groq</option>
              <option value="gemini">fail-provider=gemini</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-slate-400">X-Tomato-Shadow-Model</label>
            <select value={shadowModel} onChange={(e) => setShadowModel(e.target.value)} className="console-input w-full font-mono text-xs">
              <option value="">Disabled</option>
              <option value="groq:openai/gpt-oss-120b">groq:openai/gpt-oss-120b</option>
              <option value="groq:openai/gpt-oss-20b">groq:openai/gpt-oss-20b</option>
              <option value="gemini:gemini-3.5-flash-lite">gemini:gemini-3.5-flash-lite</option>
            </select>
          </div>
          <label className="flex items-center gap-2 pt-6 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={cacheBypass}
              onChange={(e) => setCacheBypass(e.target.checked)}
              className="rounded border-slate-600 bg-slate-950"
            />
            Send <code className="font-mono">X-Tomato-Cache: bypass</code>
          </label>
        </div>

        <div>
          <label className="mb-1 block text-xs text-slate-400">Prompt</label>
          <textarea
            rows={3}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            className="console-input w-full"
          />
        </div>

        <button type="submit" disabled={testing} className="console-btn-primary">
          <Play className="h-4 w-4" />
          {testing ? "Calling Gateway…" : "Send Request"}
        </button>

        {result && (
          <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded px-2 py-0.5 font-mono text-xs font-semibold ${
                  result.status < 400 ? "bg-emerald-500/15 text-emerald-300" : "bg-rose-500/15 text-rose-300"
                }`}
              >
                HTTP {result.status}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                RTT {result.latencyClientMs} ms
              </span>
              {Object.entries(result.headers).map(([k, v]) => (
                <span
                  key={k}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[11px] text-sky-300"
                >
                  {k}: <strong className="text-white">{v}</strong>
                </span>
              ))}
            </div>
            <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-900/60 p-3 font-mono text-xs text-slate-200">
              {typeof result.body === "string" ? result.body : JSON.stringify(result.body, null, 2)}
            </pre>
          </div>
        )}
      </form>
    </div>
  );
}
