"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  api,
  CacheStats,
  CircuitBreakerEntry,
  HealthData,
  MetricsOverview,
  TeamMetricRow,
  TraceRow,
} from "@/lib/api";
import { LedgerNotice, SectionHeader, SegmentedControl } from "./ui";

const WINDOWS = [
  { label: "1H", value: "1" },
  { label: "24H", value: "24" },
  { label: "7D", value: "168" },
];

const PROVIDER_FILTERS = [
  { label: "All", value: "" },
  { label: "groq", value: "groq" },
  { label: "gemini", value: "gemini" },
];

const CACHE_FILTERS = [
  { label: "All", value: "" },
  { label: "Hit", value: "true" },
  { label: "Miss", value: "false" },
];

const SHADOW_FILTERS = [
  { label: "Primary", value: "false" },
  { label: "Shadow", value: "true" },
  { label: "All", value: "" },
];

interface OverviewTabProps {
  health: HealthData | null;
  healthError: string | null;
  breakers: Record<string, CircuitBreakerEntry>;
}

interface LatencyPoint {
  idx: number;
  label: string;
  latencyMs: number;
  color: string;
  provider: string;
  model: string;
  status: number;
  tokens: number;
  costInr: number;
  cacheHit: boolean;
  fallbackUsed: boolean;
  piiRedacted: boolean;
}

function LatencyTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: { payload: LatencyPoint }[];
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  return (
    <div className="border border-[#111111] bg-white px-3 py-2.5 font-mono text-[11px]">
      <div className="flex items-center justify-between gap-6 border-b border-[#E2DFD7] pb-1.5">
        <span className="font-semibold uppercase text-[#111111]">{pt.provider || "gateway"}</span>
        <span className={pt.status < 400 ? "font-semibold text-[#047857]" : "font-semibold text-[#B91C1C]"}>
          {pt.status}
        </span>
      </div>
      <div className="mt-1.5 max-w-[200px] truncate text-[10px] text-[#8A8880]">{pt.model}</div>
      <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-0.5 text-[11px] tabular-nums">
        <span className="text-[#8A8880]">LATENCY</span>
        <span className="text-right font-semibold text-[#111111]">{pt.latencyMs} MS</span>
        <span className="text-[#8A8880]">TOKENS</span>
        <span className="text-right text-[#111111]">{pt.tokens.toLocaleString()}</span>
        <span className="text-[#8A8880]">COST</span>
        <span className="text-right text-[#111111]">₹{pt.costInr.toFixed(5)}</span>
      </div>
    </div>
  );
}

export default function OverviewTab({ health, healthError, breakers }: OverviewTabProps) {
  const [hoursStr, setHoursStr] = useState("24");
  const hours = Number(hoursStr);
  const [overview, setOverview] = useState<MetricsOverview | null>(null);
  const [cacheStats, setCacheStats] = useState<CacheStats | null>(null);
  const [teams, setTeams] = useState<TeamMetricRow[]>([]);
  const [traces, setTraces] = useState<TraceRow[]>([]);
  const [providerFilter, setProviderFilter] = useState("");
  const [cacheFilter, setCacheFilter] = useState("");
  const [shadowFilter, setShadowFilter] = useState("false");
  const [expandedTraceId, setExpandedTraceId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const traceParams: Record<string, string> = { limit: "50" };
      if (providerFilter) traceParams.provider = providerFilter;
      if (cacheFilter) traceParams.cache_hit = cacheFilter;
      if (shadowFilter) traceParams.is_shadow = shadowFilter;

      const [ov, tm, cs, tr] = await Promise.all([
        api.overview(hours),
        api.teamMetrics(hours),
        api.cacheStats(),
        api.traces(traceParams),
      ]);
      setOverview(ov);
      setTeams(tm.teams || []);
      setCacheStats(cs);
      setTraces(tr.traces || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load metrics");
    } finally {
      setLoading(false);
    }
  }, [hours, providerFilter, cacheFilter, shadowFilter]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const copyTraceId = async (id: string) => {
    await navigator.clipboard.writeText(id);
    setCopiedId(id);
    setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1500);
  };

  const pipelineNodes = useMemo(() => {
    const gwOk = health?.status === "ok";
    const pgOk = health?.postgres === "ok";
    const redisOk = health?.redis === "ok";
    const breakerVals = Object.values(breakers);
    const anyOpen = breakerVals.some((b) => b.state === "open");
    const anyHalf = breakerVals.some((b) => b.state === "half_open");

    const dotColor = (ok: boolean, warn = false, offline = false) =>
      offline ? "bg-[#D9381E]" : warn ? "bg-[#B45309]" : ok ? "bg-[#047857]" : "bg-[#8A8880]";

    return [
      {
        code: "01 CLIENT",
        dot: dotColor(gwOk, false, Boolean(healthError)),
        meta: "POST /v1/chat",
      },
      {
        code: "02 GUARDRAILS",
        dot: dotColor(gwOk, false, false),
        meta: overview ? `${overview.pii_redacted_count} PII MASKED` : "PII + SCHEMA",
      },
      {
        code: "03 PGVECTOR",
        dot: dotColor(pgOk && redisOk, false, Boolean(healthError)),
        meta: cacheStats ? `${cacheStats.active_entries} VECTORS` : "CACHE TTL",
      },
      {
        code: "04 GROQ/GEMINI",
        dot: dotColor(
          breakerVals.length > 0 || gwOk,
          anyHalf,
          Boolean(healthError) || anyOpen
        ),
        meta:
          breakerVals.length > 0
            ? Object.entries(breakers)
                .map(([k, v]) => `${k.toUpperCase()}:${v.state === "closed" ? "OK" : v.state.toUpperCase()}`)
                .join(" ")
            : "ACTIVE POOL",
      },
      {
        code: "05 VALKEY STREAM",
        dot: dotColor(redisOk, false, Boolean(healthError)),
        meta: redisOk ? "STREAM:OK" : healthError ? "OFFLINE" : "CHECKING",
      },
      {
        code: "06 NEON",
        dot: dotColor(pgOk, false, Boolean(healthError)),
        meta: pgOk ? "PG:OK" : healthError ? "OFFLINE" : "CHECKING",
      },
    ];
  }, [health, healthError, breakers, overview, cacheStats]);

  const latencySeries: LatencyPoint[] = useMemo(() => {
    return [...traces]
      .slice(0, 36)
      .reverse()
      .map((tr, i) => {
        let color = "#111111";
        if (tr.status_code >= 400) color = "#D9381E";
        else if (tr.fallback_used) color = "#B45309";
        else if (tr.cache_hit) color = "#047857";
        return {
          idx: i + 1,
          label: tr.created_at
            ? new Date(tr.created_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              })
            : `#${i + 1}`,
          latencyMs: Math.round(tr.latency_ms),
          color,
          provider: tr.provider,
          model: tr.model_used || tr.model_requested,
          status: tr.status_code,
          tokens: tr.total_tokens,
          costInr: tr.cost_inr,
          cacheHit: tr.cache_hit,
          fallbackUsed: tr.fallback_used,
          piiRedacted: tr.pii_redacted,
        };
      });
  }, [traces]);

  return (
    <div className="space-y-8">
      <SectionHeader
        eyebrow="01 / Telemetry Ledger"
        title="Overview"
        description="Real-time LLM gateway throughput, spend, latency percentiles, and asynchronous trace records persisted from Valkey Streams to Neon."
        actions={
          <>
            <SegmentedControl
              options={WINDOWS}
              value={hoursStr}
              onChange={setHoursStr}
              ariaLabel="Time window"
            />
            <button
              type="button"
              onClick={loadData}
              disabled={loading}
              className="ledger-btn-secondary py-1.5"
            >
              {loading ? "Loading…" : "Refresh"}
            </button>
          </>
        }
      />

      {error && <LedgerNotice variant="err">{error}</LedgerNotice>}

      {/* Editorial Hero KPI Ledger */}
      <section
        aria-label="Primary metrics"
        className="border border-[#E2DFD7] border-t-2 border-t-[#111111] bg-white"
      >
        <div className="grid grid-cols-1 divide-y divide-[#E2DFD7] sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-y-0">
          {/* Requests */}
          <div className="px-5 py-6 sm:border-r sm:border-[#E2DFD7] xl:px-6">
            <div className="ledger-eyebrow">Requests</div>
            <div className="metric-hero mt-2 text-[32px] font-semibold leading-none text-[#111111] xl:text-[40px]">
              {overview ? overview.total_requests.toLocaleString() : "—"}
            </div>
            <div className="mono-num mt-3 text-[11px] uppercase tracking-[0.06em] text-[#8A8880]">
              {overview ? `${overview.total_tokens.toLocaleString()} tokens` : "no records"}
            </div>
          </div>

          {/* p50 / p95 ms */}
          <div className="px-5 py-6 xl:px-6">
            <div className="ledger-eyebrow">p50 / p95 ms</div>
            <div className="metric-hero mt-2 text-[28px] font-semibold leading-none text-[#111111] xl:text-[38px]">
              {overview ? (
                <>
                  {Math.round(overview.p50_latency_ms).toLocaleString()}
                  <span className="mx-1 font-normal text-[#8A8880]">/</span>
                  {Math.round(overview.p95_latency_ms).toLocaleString()}
                </>
              ) : (
                "—"
              )}
            </div>
            <div className="mt-3 font-mono text-[11px] uppercase tracking-[0.06em] text-[#8A8880]">
              Primary only (ms)
            </div>
          </div>

          {/* Total Spend ₹ */}
          <div className="px-5 py-6 sm:border-r sm:border-[#E2DFD7] xl:px-6">
            <div className="ledger-eyebrow">Total Spend ₹</div>
            <div className="metric-hero mt-2 text-[30px] font-semibold leading-none text-[#111111] xl:text-[40px]">
              {overview ? `₹${overview.total_cost_inr.toFixed(4)}` : "—"}
            </div>
            <div className="mono-num mt-3 text-[11px] uppercase tracking-[0.06em] text-[#8A8880]">
              {hours === 168 ? "7d rolling window" : `${hours}h rolling window`}
            </div>
          </div>

          {/* Cache Hit % */}
          <div className="px-5 py-6 xl:px-6">
            <div className="ledger-eyebrow">Cache Hit %</div>
            <div className="metric-hero mt-2 text-[32px] font-semibold leading-none text-[#111111] xl:text-[40px]">
              {cacheStats ? `${(cacheStats.global.hit_rate * 100).toFixed(1)}%` : "—"}
            </div>
            <div className="mono-num mt-3 text-[11px] uppercase tracking-[0.06em] text-[#8A8880]">
              {cacheStats ? `${cacheStats.active_entries} pgvector entries` : "semantic cache"}
            </div>
          </div>
        </div>

        {/* Secondary Metadata Strip */}
        <div className="grid grid-cols-1 divide-y divide-[#E2DFD7] border-t border-[#E2DFD7] bg-[#F6F5F1] sm:grid-cols-3 sm:divide-x sm:divide-y-0">
          <div className="flex items-baseline justify-between gap-4 px-5 py-3 xl:px-6">
            <span className="ledger-eyebrow">Error Rate</span>
            <span
              className={`mono-num text-[13px] font-semibold ${
                overview && overview.error_rate > 0.05 ? "text-[#B91C1C]" : "text-[#111111]"
              }`}
            >
              {overview ? `${(overview.error_rate * 100).toFixed(1)}%` : "—"}
              {overview && (
                <span className="ml-1.5 text-[11px] font-normal text-[#8A8880]">
                  ({overview.error_count})
                </span>
              )}
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-4 px-5 py-3 xl:px-6">
            <span className="ledger-eyebrow">Fallback Rate</span>
            <span
              className={`mono-num text-[13px] font-semibold ${
                overview && overview.fallback_rate > 0 ? "text-[#B45309]" : "text-[#111111]"
              }`}
            >
              {overview ? `${(overview.fallback_rate * 100).toFixed(1)}%` : "—"}
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-4 px-5 py-3 xl:px-6">
            <span className="ledger-eyebrow">PII Redacted</span>
            <span className="mono-num text-[13px] font-semibold text-[#111111]">
              {overview ? overview.pii_redacted_count.toLocaleString() : "—"}
            </span>
          </div>
        </div>
      </section>

      {/* Architectural Pipeline Diagram */}
      <section aria-label="Request pipeline schematic" className="ledger-panel overflow-x-auto">
        <div className="flex items-center justify-between border-b border-[#E2DFD7] px-5 py-2.5">
          <span className="ledger-eyebrow">Architectural Pipeline</span>
          <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#8A8880]">
            Async Trace Path — Zero Postgres Writes on Hot Path
          </span>
        </div>
        <div className="flex min-w-max items-center justify-between px-5 py-4 font-mono text-[11px]">
          {pipelineNodes.map((node, idx) => (
            <Fragment key={node.code}>
              <div className="flex flex-col gap-1">
                <div className="inline-flex items-center gap-2 whitespace-nowrap font-semibold text-[#111111]">
                  <span className={`inline-block h-1.5 w-1.5 rounded-full ${node.dot}`} />
                  <span>[{node.code}]</span>
                </div>
                <span className="pl-3.5 text-[10px] uppercase tracking-[0.06em] text-[#8A8880]">
                  {node.meta}
                </span>
              </div>
              {idx < pipelineNodes.length - 1 && (
                <span className="px-3 text-[#8A8880] select-none" aria-hidden="true">
                  ──▶
                </span>
              )}
            </Fragment>
          ))}
        </div>
      </section>

      {/* Two-Column Ruled Data Ledger Split */}
      <section className="ledger-panel grid grid-cols-1 divide-y divide-[#E2DFD7] xl:grid-cols-12 xl:divide-x xl:divide-y-0">
        {/* Latency Profile */}
        <div className="flex flex-col p-6 xl:col-span-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="ledger-eyebrow">Series / MS</div>
              <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
                Latency Profile
              </h2>
            </div>
            <div className="flex items-center gap-3 font-mono text-[10px] uppercase tracking-[0.08em] text-[#52524E]">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 bg-[#111111]" /> OK
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 bg-[#047857]" /> HIT
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 bg-[#B45309]" /> FB
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 bg-[#D9381E]" /> ERR
              </span>
            </div>
          </div>

          <div className="mt-5 h-[220px] w-full">
            {latencySeries.length === 0 ? (
              <div className="flex h-full items-center justify-center border border-dashed border-[#E2DFD7] font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]">
                No trace samples in filter
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={latencySeries}
                  margin={{ top: 4, right: 2, left: -18, bottom: 0 }}
                  barCategoryGap="24%"
                >
                  <CartesianGrid vertical={false} stroke="#E2DFD7" strokeDasharray="2 2" />
                  <XAxis
                    dataKey="label"
                    tick={{ fill: "#8A8880", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                    axisLine={{ stroke: "#111111" }}
                    tickLine={false}
                    minTickGap={26}
                  />
                  <YAxis
                    tick={{ fill: "#8A8880", fontSize: 10, fontFamily: "var(--font-plus-jakarta)" }}
                    axisLine={false}
                    tickLine={false}
                    width={46}
                  />
                  <Tooltip content={<LatencyTooltip />} cursor={{ fill: "#EFECE4" }} />
                  <Bar dataKey="latencyMs" maxBarSize={10}>
                    {latencySeries.map((pt) => (
                      <Cell key={pt.idx} fill={pt.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>

        {/* Teams Spend & Latency Ledger */}
        <div className="flex flex-col xl:col-span-7">
          <div className="flex items-end justify-between border-b border-[#E2DFD7] px-6 py-4">
            <div>
              <div className="ledger-eyebrow">Allocation</div>
              <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
                Teams & Spend Ledger
              </h2>
            </div>
            <span className="mono-num text-[11px] uppercase tracking-[0.08em] text-[#8A8880]">
              {teams.length} active
            </span>
          </div>

          <div className="flex-1 overflow-x-auto">
            <table className="w-full text-left">
              <thead className="border-b border-[#111111] bg-[#F6F5F1]">
                <tr className="ledger-eyebrow">
                  <th className="px-6 py-2.5 font-medium">Team</th>
                  <th className="px-4 py-2.5 text-right font-medium">Req</th>
                  <th className="px-4 py-2.5 text-right font-medium">p50 / p95</th>
                  <th className="px-4 py-2.5 text-right font-medium">Err</th>
                  <th className="min-w-[180px] px-6 py-2.5 font-medium">Spend / Budget ₹</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2DFD7] text-[13px]">
                {teams.map((t) => {
                  const pct =
                    t.budget_inr > 0 ? Math.min(100, (t.spend_inr / t.budget_inr) * 100) : 0;
                  const barFill =
                    pct > 85 ? "bg-[#D9381E]" : pct > 60 ? "bg-[#B45309]" : "bg-[#111111]";
                  return (
                    <tr key={t.team_id} className="transition-colors hover:bg-[#F6F5F1]">
                      <td className="px-6 py-3">
                        <div className="font-medium text-[#111111]">{t.team_name}</div>
                        <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-[#8A8880]">
                          {t.routing_policy}
                        </div>
                      </td>
                      <td className="mono-num px-4 py-3 text-right text-[12px] text-[#111111]">
                        {t.requests.toLocaleString()}
                      </td>
                      <td className="mono-num px-4 py-3 text-right text-[12px] text-[#52524E]">
                        {Math.round(t.p50_latency_ms)} / {Math.round(t.p95_latency_ms)}
                      </td>
                      <td
                        className={`mono-num px-4 py-3 text-right text-[12px] ${
                          t.error_rate > 0.05 ? "font-semibold text-[#B91C1C]" : "text-[#52524E]"
                        }`}
                      >
                        {(t.error_rate * 100).toFixed(1)}%
                      </td>
                      <td className="px-6 py-3">
                        <div className="flex items-center justify-between gap-2 font-mono text-[11px] tabular-nums whitespace-nowrap">
                          <span className="font-semibold text-[#111111]">
                            ₹{t.spend_inr.toFixed(4)}
                          </span>
                          <span className="text-[#8A8880]">/ ₹{t.budget_inr.toFixed(2)}</span>
                        </div>
                        <div className="mt-1.5 h-[2px] w-full bg-[#E2DFD7]">
                          <div
                            className={`h-full ${barFill}`}
                            style={{ width: `${Math.max(pct, t.spend_inr > 0 ? 2 : 0)}%` }}
                          />
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {!loading && teams.length === 0 && (
                  <tr>
                    <td
                      colSpan={5}
                      className="px-6 py-10 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]"
                    >
                      No team telemetry recorded in window
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* High-Density Traces Ledger */}
      <section className="ledger-panel border-t-2 border-t-[#111111]">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#E2DFD7] px-6 py-4">
          <div>
            <div className="ledger-eyebrow">Audit Trail</div>
            <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.02em] text-[#111111]">
              Traces Ledger
            </h2>
            <p className="mt-0.5 text-[12px] text-[#52524E]">
              {traces.length} records loaded. Select any row to inspect metadata and JSON payload.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <SegmentedControl
              options={PROVIDER_FILTERS}
              value={providerFilter}
              onChange={setProviderFilter}
              ariaLabel="Provider filter"
            />
            <SegmentedControl
              options={CACHE_FILTERS}
              value={cacheFilter}
              onChange={setCacheFilter}
              ariaLabel="Cache filter"
            />
            <SegmentedControl
              options={SHADOW_FILTERS}
              value={shadowFilter}
              onChange={setShadowFilter}
              ariaLabel="Traffic filter"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="border-b border-[#111111] bg-[#F6F5F1]">
              <tr className="ledger-eyebrow">
                <th className="w-8 py-2.5 pl-5 pr-1" aria-label="Expand" />
                <th className="px-3 py-2.5 font-medium">Time</th>
                <th className="px-3 py-2.5 font-medium">Status</th>
                <th className="px-3 py-2.5 font-medium">Provider / Model</th>
                <th className="px-3 py-2.5 text-right font-medium">Tokens</th>
                <th className="px-3 py-2.5 text-right font-medium">Cost ₹</th>
                <th className="px-3 py-2.5 text-right font-medium">Latency</th>
                <th className="py-2.5 pl-3 pr-6 font-medium">Flags</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E2DFD7] font-mono text-[12px]">
              {traces.map((tr) => {
                const isOpen = expandedTraceId === tr.id;
                const toggle = () => setExpandedTraceId(isOpen ? null : tr.id);
                return (
                  <Fragment key={tr.id}>
                    <tr
                      tabIndex={0}
                      aria-expanded={isOpen}
                      onClick={toggle}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          toggle();
                        }
                      }}
                      className={`cursor-pointer transition-colors ${
                        isOpen ? "bg-[#EFECE4]" : "hover:bg-[#F6F5F1]"
                      }`}
                    >
                      <td className="relative py-2.5 pl-5 pr-1 text-[10px] text-[#8A8880]">
                        {isOpen && (
                          <span
                            className="absolute bottom-0 left-0 top-0 w-[2px] bg-[#D9381E]"
                            aria-hidden="true"
                          />
                        )}
                        {isOpen ? "▾" : "▸"}
                      </td>
                      <td className="mono-num px-3 py-2.5 text-[11px] text-[#52524E]">
                        {tr.created_at ? new Date(tr.created_at).toLocaleTimeString() : "—"}
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={tr.status_code < 400 ? "badge-ok" : "badge-err"}>
                          {tr.status_code}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className="font-semibold text-[#111111]">{tr.provider || "—"}</span>
                        <span className="mx-1.5 text-[#8A8880]">/</span>
                        <span className="text-[#52524E]">
                          {tr.model_used || tr.model_requested}
                        </span>
                      </td>
                      <td className="mono-num px-3 py-2.5 text-right text-[#111111]">
                        {tr.total_tokens.toLocaleString()}
                      </td>
                      <td className="mono-num px-3 py-2.5 text-right text-[#111111]">
                        ₹{tr.cost_inr.toFixed(6)}
                      </td>
                      <td className="mono-num px-3 py-2.5 text-right font-semibold text-[#111111]">
                        {Math.round(tr.latency_ms)} ms
                      </td>
                      <td className="py-2.5 pl-3 pr-6">
                        <div className="flex flex-wrap gap-1.5">
                          {tr.cache_hit && <span className="badge-ok">HIT</span>}
                          {tr.fallback_used && <span className="badge-warn">FALLBACK</span>}
                          {tr.pii_redacted && <span className="badge-err">PII</span>}
                          {tr.is_shadow && <span className="badge-neutral">SHADOW</span>}
                          {tr.error_type && <span className="badge-err">{tr.error_type}</span>}
                          {!tr.cache_hit &&
                            !tr.fallback_used &&
                            !tr.pii_redacted &&
                            !tr.is_shadow &&
                            !tr.error_type && <span className="text-[#8A8880]">—</span>}
                        </div>
                      </td>
                    </tr>

                    {isOpen && (
                      <tr className="bg-[#F6F5F1]">
                        <td colSpan={8} className="relative px-6 py-5 pl-11">
                          <span
                            className="absolute bottom-0 left-0 top-0 w-[2px] bg-[#D9381E]"
                            aria-hidden="true"
                          />
                          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                            <div className="grid grid-cols-2 gap-4 text-[12px] lg:col-span-6">
                              <div>
                                <div className="ledger-eyebrow">Trace ID</div>
                                <div className="mt-1 flex items-center gap-2">
                                  <span className="truncate text-[#111111]" title={tr.id}>
                                    {tr.id}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      copyTraceId(tr.id);
                                    }}
                                    className="ledger-btn-subtle px-1.5 py-0.5 text-[10px]"
                                  >
                                    {copiedId === tr.id ? "Copied" : "Copy"}
                                  </button>
                                </div>
                              </div>
                              <div>
                                <div className="ledger-eyebrow">Route</div>
                                <div className="mt-1 text-[#111111]">
                                  {tr.route || "/v1/chat/completions"}
                                </div>
                              </div>
                              <div>
                                <div className="ledger-eyebrow">Requested → Used</div>
                                <div className="mt-1 text-[#52524E]">
                                  {tr.model_requested} →{" "}
                                  <span className="text-[#111111]">
                                    {tr.provider}/{tr.model_used}
                                  </span>
                                </div>
                              </div>
                              <div>
                                <div className="ledger-eyebrow">Tokens (In / Out / Total)</div>
                                <div className="mono-num mt-1 text-[#111111]">
                                  {tr.prompt_tokens} / {tr.completion_tokens} / {tr.total_tokens}
                                </div>
                              </div>
                              <div>
                                <div className="ledger-eyebrow">Timing</div>
                                <div className="mono-num mt-1 text-[#111111]">
                                  {Math.round(tr.latency_ms)} ms
                                  {tr.ttft_ms !== null && (
                                    <span className="text-[#8A8880]">
                                      {" "}
                                      (TTFT {Math.round(tr.ttft_ms)} ms)
                                    </span>
                                  )}
                                </div>
                              </div>
                              <div>
                                <div className="ledger-eyebrow">Cost</div>
                                <div className="mono-num mt-1 text-[#111111]">
                                  ₹{tr.cost_inr.toFixed(6)}
                                </div>
                              </div>
                            </div>
                            <div className="lg:col-span-6">
                              <div className="ledger-eyebrow mb-1.5">Raw Trace Record</div>
                              <pre className="max-h-44 overflow-auto border border-[#E2DFD7] bg-white p-3 font-mono text-[11px] leading-relaxed text-[#52524E]">
                                {JSON.stringify(tr, null, 2)}
                              </pre>
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}

              {!loading && traces.length === 0 && (
                <tr>
                  <td
                    colSpan={8}
                    className="px-6 py-12 text-center text-[11px] uppercase tracking-[0.08em] text-[#8A8880]"
                  >
                    No traces match the current filter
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
