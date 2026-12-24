"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Play, Plus, Rocket } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, EvalDataset, EvalRun, PromptSummary, PromptVersion } from "@/lib/api";

export default function PromptsTab() {
  const [prompts, setPrompts] = useState<PromptSummary[]>([]);
  const [selectedPromptId, setSelectedPromptId] = useState<string>("");
  const [versions, setVersions] = useState<PromptVersion[]>([]);
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [runs, setRuns] = useState<EvalRun[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [newTemplate, setNewTemplate] = useState("");
  const [newModel, setNewModel] = useState("gemini-3.5-flash-lite");
  const [showNewVersion, setShowNewVersion] = useState(false);
  const [runningEval, setRunningEval] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMeta = useCallback(async () => {
    try {
      const [pRes, dRes, rRes] = await Promise.all([api.prompts(), api.datasets(), api.evalRuns()]);
      const pList = pRes.prompts || [];
      setPrompts(pList);
      setDatasets(dRes.datasets || []);
      const rList = rRes.runs || [];
      setRuns(rList);
      if (!selectedRunId && rList.length > 0) setSelectedRunId(rList[0].id);

      if (!selectedPromptId && pList.length > 0) {
        const def = pList.find((p) => p.name === "tomato_refund_policy") || pList[0];
        setSelectedPromptId(def.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load prompts & evals");
    }
  }, [selectedPromptId, selectedRunId]);

  const loadVersions = useCallback(async (pid: string) => {
    if (!pid) return;
    try {
      const res = await api.promptVersions(pid);
      setVersions(res.versions || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load versions");
    }
  }, []);

  useEffect(() => {
    loadMeta();
  }, [loadMeta]);

  useEffect(() => {
    if (selectedPromptId) loadVersions(selectedPromptId);
  }, [selectedPromptId, loadVersions]);

  const handlePromote = async (versionId: string) => {
    if (!selectedPromptId) return;
    setError(null);
    setNotice(null);
    try {
      const res = await api.promotePrompt(selectedPromptId, versionId);
      setNotice(`Promoted v${res.version} live in Valkey with zero deploy.`);
      await Promise.all([loadVersions(selectedPromptId), loadMeta()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to promote version");
    }
  };

  const handleCreateVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedPromptId || !newTemplate.trim()) return;
    setError(null);
    try {
      await api.createPromptVersion(selectedPromptId, { template: newTemplate, model: newModel });
      setNewTemplate("");
      setShowNewVersion(false);
      await Promise.all([loadVersions(selectedPromptId), loadMeta()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create version");
    }
  };

  const handleRunEval = async () => {
    if (!selectedPromptId || versions.length === 0 || datasets.length === 0) return;
    setRunningEval(true);
    setError(null);
    setNotice("Running comparison eval across Groq & Gemini…");
    try {
      const targetVers = [...versions].sort((a, b) => a.version - b.version).slice(-2);
      const started = await api.triggerEval({
        prompt_id: selectedPromptId,
        dataset_id: datasets[0].id,
        version_ids: targetVers.map((v) => v.id),
        models: ["openai/gpt-oss-20b", "gemini-3.5-flash-lite"],
      });
      setSelectedRunId(started.run_id);

      let latest: EvalRun | null = null;
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        latest = await api.evalRun(started.run_id);
        if (latest.status === "completed" || latest.status === "failed") break;
      }
      const rRes = await api.evalRuns();
      setRuns(rRes.runs || []);
      if (latest?.status === "completed") {
        setNotice("Eval comparison completed.");
      } else {
        setError(latest?.results?.error || "Eval did not complete in time.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to trigger eval");
    } finally {
      setRunningEval(false);
    }
  };

  const activeRun = runs.find((r) => r.id === selectedRunId) || runs[0] || null;
  const matrix = activeRun?.results?.matrix || [];
  const chartData = matrix.map((m) => ({
    label: `v${m.version} · ${m.provider}`,
    accuracyPct: Math.round(m.accuracy * 100),
    latencyMs: Math.round(m.avg_latency_ms),
  }));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">Prompts & Eval Studio</h1>
          <p className="text-sm text-slate-400">
            Versioned prompts with live Valkey promotion & v1 vs v2 model comparisons.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedPromptId}
            onChange={(e) => setSelectedPromptId(e.target.value)}
            className="console-input text-xs"
          >
            {prompts.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} (v{p.active_version ?? "—"})
              </option>
            ))}
          </select>
          <button onClick={() => setShowNewVersion((v) => !v)} className="console-btn-secondary text-xs">
            <Plus className="h-3.5 w-3.5" />
            New Version
          </button>
          <button
            onClick={handleRunEval}
            disabled={runningEval || versions.length === 0 || datasets.length === 0}
            className="console-btn-primary text-xs"
          >
            <Play className="h-3.5 w-3.5" />
            {runningEval ? "Running Eval…" : "Run v1 vs v2 Eval"}
          </button>
        </div>
      </div>

      {notice && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {showNewVersion && (
        <form onSubmit={handleCreateVersion} className="console-card space-y-3 p-5">
          <div className="text-sm font-semibold text-white">Create Prompt Version</div>
          <textarea
            required
            rows={4}
            value={newTemplate}
            onChange={(e) => setNewTemplate(e.target.value)}
            placeholder="Write template with {{order_id}}, {{customer_name}}, {{policy_days}}…"
            className="console-input w-full font-mono text-xs"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <select value={newModel} onChange={(e) => setNewModel(e.target.value)} className="console-input text-xs">
              <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite</option>
              <option value="openai/gpt-oss-20b">openai/gpt-oss-20b</option>
              <option value="openai/gpt-oss-120b">openai/gpt-oss-120b</option>
            </select>
            <div className="flex gap-2">
              <button type="button" onClick={() => setShowNewVersion(false)} className="console-btn-secondary text-xs">
                Cancel
              </button>
              <button type="submit" className="console-btn-primary text-xs">
                Save Version
              </button>
            </div>
          </div>
        </form>
      )}

      {/* Versions Grid */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {versions.map((v) => (
          <div
            key={v.id}
            className={`console-card flex flex-col p-5 ${
              v.is_active ? "ring-1 ring-emerald-500/40" : ""
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm font-semibold text-white">v{v.version}</span>
                {v.is_active && (
                  <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] font-medium text-emerald-300">
                    ACTIVE LIVE
                  </span>
                )}
                {v.model && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                    {v.model}
                  </span>
                )}
              </div>
              {!v.is_active && (
                <button
                  onClick={() => handlePromote(v.id)}
                  className="console-btn-secondary py-1 text-xs text-emerald-300 hover:border-emerald-500/40"
                >
                  <Rocket className="h-3.5 w-3.5" />
                  Promote Live
                </button>
              )}
            </div>
            <pre className="mt-3 flex-1 whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs text-slate-300">
              {v.template}
            </pre>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {v.variables.map((name) => (
                <span
                  key={name}
                  className="rounded bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-300"
                >
                  {`{{${name}}}`}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>

      {/* Eval Comparison Matrix */}
      <div className="console-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-white">Eval Comparison Matrix</h2>
            <p className="text-xs text-slate-400">
              {activeRun
                ? `Dataset: ${activeRun.dataset_name || "—"} · Status: ${activeRun.status}`
                : "No eval runs yet."}
            </p>
          </div>
          {runs.length > 0 && (
            <select
              value={activeRun?.id || ""}
              onChange={(e) => setSelectedRunId(e.target.value)}
              className="console-input py-1.5 font-mono text-xs"
            >
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.created_at ? new Date(r.created_at).toLocaleString() : r.id.slice(0, 8)} ({r.status})
                </option>
              ))}
            </select>
          )}
        </div>

        {chartData.length > 0 && (
          <div className="grid grid-cols-1 gap-4 p-5 lg:grid-cols-2">
            <div className="h-56">
              <div className="mb-2 text-xs font-medium text-slate-400">Accuracy (%)</div>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis domain={[0, 100]} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: "12px" }} />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <Bar dataKey="accuracyPct" name="Accuracy %" fill="#10b981" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="h-56">
              <div className="mb-2 text-xs font-medium text-slate-400">Average Latency (ms)</div>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: "12px" }} />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <Bar dataKey="latencyMs" name="Avg Latency ms" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}

        <div className="overflow-x-auto border-t border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/60 text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Version</th>
                <th className="px-4 py-3 font-medium">Model</th>
                <th className="px-4 py-3 font-medium">Accuracy</th>
                <th className="px-4 py-3 font-medium">Avg / p95 Latency</th>
                <th className="px-4 py-3 font-medium">Tokens</th>
                <th className="px-4 py-3 font-medium">Cost (₹)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {matrix.map((row) => (
                <tr key={`${row.version_id}-${row.model}`} className="hover:bg-slate-800/30">
                  <td className="px-4 py-3 font-mono font-semibold text-white">v{row.version}</td>
                  <td className="px-4 py-3 font-mono text-slate-300">
                    {row.model} <span className="text-slate-500">({row.provider})</span>
                  </td>
                  <td className="px-4 py-3 font-mono text-emerald-300">
                    {(row.accuracy * 100).toFixed(1)}%{" "}
                    <span className="text-slate-500">({row.passed}/{row.total})</span>
                  </td>
                  <td className="px-4 py-3 font-mono text-sky-300">
                    {Math.round(row.avg_latency_ms)} / {Math.round(row.p95_latency_ms)} ms
                  </td>
                  <td className="px-4 py-3 font-mono text-slate-300">{row.total_tokens.toLocaleString()}</td>
                  <td className="px-4 py-3 font-mono text-slate-200">₹{row.total_cost_inr.toFixed(6)}</td>
                </tr>
              ))}
              {matrix.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                    Click &ldquo;Run v1 vs v2 Eval&rdquo; to generate a live comparison matrix.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
