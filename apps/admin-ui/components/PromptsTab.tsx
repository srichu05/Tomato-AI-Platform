"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, EvalDataset, EvalRun, PromptSummary, PromptVersion } from "@/lib/api";
import { LedgerNotice, MenuSelect, SectionHeader, SegmentedControl } from "./ui";

const MODEL_OPTIONS = [
  { value: "gemini-3.5-flash-lite", label: "gemini-3.5-flash-lite" },
  { value: "openai/gpt-oss-20b", label: "openai/gpt-oss-20b" },
  { value: "openai/gpt-oss-120b", label: "openai/gpt-oss-120b" },
];

interface EvalChartPoint {
  label: string;
  accuracyPct: number;
  latencyMs: number;
}

function EvalTooltip({
  active,
  payload,
  unit,
  metricLabel,
}: {
  active?: boolean;
  payload?: { value: number; payload: EvalChartPoint }[];
  unit: string;
  metricLabel: string;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0];
  return (
    <div className="border border-[#111111] bg-white px-3 py-2 font-mono text-[11px]">
      <div className="border-b border-[#E2DFD7] pb-1 font-semibold text-[#111111]">
        {pt.payload.label}
      </div>
      <div className="mt-1 flex items-center justify-between gap-5 tabular-nums">
        <span className="uppercase text-[#8A8880]">{metricLabel}</span>
        <span className="font-semibold text-[#111111]">
          {pt.value}
          {unit}
        </span>
      </div>
    </div>
  );
}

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
      setError(err instanceof Error ? err.message : "Failed to load prompts and evals");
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
      setNotice("Saved new prompt version.");
      await Promise.all([loadVersions(selectedPromptId), loadMeta()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create version");
    }
  };

  const handleRunEval = async () => {
    if (!selectedPromptId || versions.length === 0 || datasets.length === 0) return;
    setRunningEval(true);
    setError(null);
    setNotice("Running comparison eval across Groq and Gemini…");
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
  const chartData: EvalChartPoint[] = matrix.map((m) => ({
    label: `v${m.version} ${m.provider}`,
    accuracyPct: Math.round(m.accuracy * 100),
    latencyMs: Math.round(m.avg_latency_ms),
  }));

  const promptSelectOptions = prompts.map((p) => ({
    value: p.id,
    label: p.name,
    meta: p.active_version != null ? `v${p.active_version}` : undefined,
  }));

  const runSelectOptions = runs.map((r) => ({
    value: r.id,
    label: r.created_at ? new Date(r.created_at).toLocaleString() : r.id.slice(0, 8),
    meta: r.status,
  }));

  return (
    <div className="space-y-8">
      <SectionHeader
        eyebrow="03 / Evaluation Studio"
        title="Prompts & Evals"
        description="Versioned templates with 1-click live Valkey promotion and matrix benchmarking across Groq and Gemini."
        actions={
          <>
            <MenuSelect
              options={promptSelectOptions}
              value={selectedPromptId}
              onChange={setSelectedPromptId}
              placeholder="Select prompt"
              ariaLabel="Select prompt"
              className="min-w-[230px]"
            />
            <button
              type="button"
              onClick={() => setShowNewVersion((v) => !v)}
              className="ledger-btn-secondary py-2"
            >
              + New Version
            </button>
            <button
              type="button"
              onClick={handleRunEval}
              disabled={runningEval || versions.length === 0 || datasets.length === 0}
              className="ledger-btn-accent py-2"
            >
              {runningEval ? "Running Eval…" : "Run v1 vs v2 Eval"}
            </button>
          </>
        }
      />

      {notice && <LedgerNotice variant="ok">{notice}</LedgerNotice>}
      {error && <LedgerNotice variant="err">{error}</LedgerNotice>}

      {showNewVersion && (
        <form
          onSubmit={handleCreateVersion}
          className="ledger-panel space-y-4 border-t-2 border-t-[#111111] p-6"
        >
          <div className="ledger-eyebrow">Draft Template</div>
          <textarea
            required
            rows={4}
            value={newTemplate}
            onChange={(e) => setNewTemplate(e.target.value)}
            placeholder="Write template with {{order_id}}, {{customer_name}}, {{policy_days}}…"
            className="ledger-input w-full font-mono text-[12px] leading-relaxed"
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="overflow-x-auto">
              <SegmentedControl
                options={MODEL_OPTIONS}
                value={newModel}
                onChange={setNewModel}
                ariaLabel="Target model"
              />
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setShowNewVersion(false)}
                className="ledger-btn-subtle"
              >
                Cancel
              </button>
              <button type="submit" className="ledger-btn-primary">
                Save Version
              </button>
            </div>
          </div>
        </form>
      )}

      {/* Ruled Version Registry Split */}
      <section
        aria-label="Prompt versions"
        className="ledger-panel grid grid-cols-1 divide-y divide-[#E2DFD7] lg:grid-cols-2 lg:divide-x lg:divide-y-0"
      >
        {versions.map((v) => (
          <div
            key={v.id}
            className={`relative flex flex-col p-6 ${v.is_active ? "bg-white" : "bg-[#FAF9F6]"}`}
          >
            {v.is_active && (
              <span
                className="absolute bottom-0 left-0 top-0 w-[3px] bg-[#D9381E]"
                aria-hidden="true"
              />
            )}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E2DFD7] pb-3">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="font-display text-[20px] font-semibold tracking-[-0.02em] text-[#111111]">
                  v{v.version}
                </span>
                {v.is_active && <span className="badge-ok">ACTIVE LIVE</span>}
                {v.model && <span className="badge-neutral">{v.model}</span>}
              </div>
              {!v.is_active && (
                <button
                  type="button"
                  onClick={() => handlePromote(v.id)}
                  className="ledger-btn-accent px-3 py-1 text-[10px]"
                >
                  Promote Live
                </button>
              )}
            </div>

            <pre className="mt-4 flex-1 whitespace-pre-wrap border border-[#E2DFD7] bg-[#F6F5F1] p-4 font-mono text-[12px] leading-relaxed text-[#111111]">
              {v.template}
            </pre>

            {v.variables.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {v.variables.map((name) => (
                  <span key={name} className="badge-neutral">{`{{${name}}}`}</span>
                ))}
              </div>
            )}
          </div>
        ))}
        {versions.length === 0 && (
          <div className="col-span-full px-6 py-12 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]">
            Select a prompt to view its versions
          </div>
        )}
      </section>

      {/* Eval Comparison Matrix */}
      <section className="ledger-panel border-t-2 border-t-[#111111]">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#E2DFD7] px-6 py-4">
          <div>
            <div className="ledger-eyebrow">Benchmark</div>
            <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
              Eval Comparison Matrix
            </h2>
            <p className="mt-0.5 font-mono text-[11px] uppercase tracking-[0.06em] text-[#8A8880]">
              {activeRun
                ? `DATASET: ${activeRun.dataset_name || "—"} · STATUS: ${activeRun.status}`
                : "NO EVAL RUNS RECORDED"}
            </p>
          </div>
          {runs.length > 0 && (
            <MenuSelect
              options={runSelectOptions}
              value={activeRun?.id || ""}
              onChange={setSelectedRunId}
              placeholder="Select eval run"
              ariaLabel="Select eval run"
              align="right"
              className="min-w-[240px]"
            />
          )}
        </div>

        {chartData.length > 0 && (
          <div className="grid grid-cols-1 divide-y divide-[#E2DFD7] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
            <div className="p-6">
              <div className="mb-3 flex items-center justify-between">
                <span className="ledger-eyebrow">Accuracy %</span>
                <span className="font-mono text-[10px] text-[#8A8880]">HIGHER IS BETTER</span>
              </div>
              <div className="h-[190px]">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={chartData}
                    margin={{ top: 4, right: 6, left: -20, bottom: 0 }}
                  >
                    <CartesianGrid vertical={false} stroke="#E2DFD7" strokeDasharray="2 2" />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: "#52524E", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                      axisLine={{ stroke: "#111111" }}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 100]}
                      tick={{ fill: "#8A8880", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      content={<EvalTooltip unit="%" metricLabel="accuracy" />}
                      cursor={{ fill: "#EFECE4" }}
                    />
                    <Bar dataKey="accuracyPct" fill="#111111" maxBarSize={20} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="p-6">
              <div className="mb-3 flex items-center justify-between">
                <span className="ledger-eyebrow">Average Latency MS</span>
                <span className="font-mono text-[10px] text-[#8A8880]">LOWER IS BETTER</span>
              </div>
              <div className="h-[190px]">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={chartData}
                    margin={{ top: 4, right: 6, left: -16, bottom: 0 }}
                  >
                    <CartesianGrid vertical={false} stroke="#E2DFD7" strokeDasharray="2 2" />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: "#52524E", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                      axisLine={{ stroke: "#111111" }}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: "#8A8880", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      content={<EvalTooltip unit=" ms" metricLabel="avg latency" />}
                      cursor={{ fill: "#EFECE4" }}
                    />
                    <Bar dataKey="latencyMs" fill="#D9381E" maxBarSize={20} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        <div className="overflow-x-auto border-t border-[#E2DFD7]">
          <table className="w-full text-left">
            <thead className="border-b border-[#111111] bg-[#F6F5F1]">
              <tr className="ledger-eyebrow">
                <th className="px-6 py-2.5 font-medium">Version</th>
                <th className="px-4 py-2.5 font-medium">Model</th>
                <th className="min-w-[160px] px-4 py-2.5 font-medium">Accuracy</th>
                <th className="px-4 py-2.5 text-right font-medium">Avg / p95 ms</th>
                <th className="px-4 py-2.5 text-right font-medium">Tokens</th>
                <th className="px-6 py-2.5 text-right font-medium">Cost ₹</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E2DFD7] font-mono text-[12px]">
              {matrix.map((row) => {
                const pct = Math.round(row.accuracy * 100);
                return (
                  <tr
                    key={`${row.version_id}-${row.model}`}
                    className="transition-colors hover:bg-[#F6F5F1]"
                  >
                    <td className="mono-num px-6 py-3 font-semibold text-[#111111]">
                      v{row.version}
                    </td>
                    <td className="px-4 py-3 text-[#111111]">
                      {row.model} <span className="text-[#8A8880]">({row.provider})</span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-between gap-2 text-[11px] tabular-nums whitespace-nowrap">
                        <span
                          className={
                            pct >= 80 ? "font-semibold text-[#047857]" : "font-semibold text-[#111111]"
                          }
                        >
                          {(row.accuracy * 100).toFixed(1)}%
                        </span>
                        <span className="text-[#8A8880]">
                          {row.passed}/{row.total}
                        </span>
                      </div>
                      <div className="mt-1.5 h-[2px] w-full bg-[#E2DFD7]">
                        <div
                          className={`h-full ${
                            pct >= 80 ? "bg-[#047857]" : pct >= 50 ? "bg-[#B45309]" : "bg-[#D9381E]"
                          }`}
                          style={{ width: `${Math.max(pct, 2)}%` }}
                        />
                      </div>
                    </td>
                    <td className="mono-num px-4 py-3 text-right text-[#111111]">
                      {Math.round(row.avg_latency_ms)} / {Math.round(row.p95_latency_ms)}
                    </td>
                    <td className="mono-num px-4 py-3 text-right text-[#52524E]">
                      {row.total_tokens.toLocaleString()}
                    </td>
                    <td className="mono-num px-6 py-3 text-right font-semibold text-[#111111]">
                      ₹{row.total_cost_inr.toFixed(6)}
                    </td>
                  </tr>
                );
              })}
              {matrix.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
                    className="px-6 py-10 text-center text-[11px] uppercase tracking-[0.08em] text-[#8A8880]"
                  >
                    Run v1 vs v2 Eval to populate comparison matrix
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
