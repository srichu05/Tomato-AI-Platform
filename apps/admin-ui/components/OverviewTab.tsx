"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, RefreshCw } from "lucide-react";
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
import { api, CacheStats, MetricsOverview, TeamMetricRow, TraceRow } from "@/lib/api";

const WINDOWS = [
  { label: "1h", hours: 1 },
  { label: "24h", hours: 24 },
  { label: "7d", hours: 168 },
];

export default function OverviewTab() {
  const [hours, setHours] = useState(24);
  const [overview, setOverview] = useState<MetricsOverview | null>(null);
  const [cacheStats, setCacheStats] = useState<CacheStats | null>(null);
  const [teams, setTeams] = useState<TeamMetricRow[]>([]);
  const [traces, setTraces] = useState<TraceRow[]>([]);
  const [providerFilter, setProviderFilter] = useState("");
  const [cacheFilter, setCacheFilter] = useState("");
  const [shadowFilter, setShadowFilter] = useState("false");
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

  const kpis = [
    {
      label: "Total Requests",
      value: overview ? overview.total_requests.toLocaleString() : "—",
      sub: overview ? `${overview.total_tokens.toLocaleString()} tokens` : "",
      color: "text-white",
    },
    {
      label: "p50 / p95 Latency",
      value: overview ? `${Math.round(overview.p50_latency_ms)} / ${Math.round(overview.p95_latency_ms)} ms` : "—",
      sub: "Excluding shadow calls",
      color: "text-sky-300",
    },
    {
      label: "Error Rate",
      value: overview ? `${(overview.error_rate * 100).toFixed(1)}%` : "—",
      sub: overview ? `${overview.error_count} errors` : "",
      color: overview && overview.error_rate > 0.05 ? "text-rose-400" : "text-emerald-300",
    },
    {
      label: "Cache Hit Rate",
      value: cacheStats ? `${(cacheStats.global.hit_rate * 100).toFixed(1)}%` : "—",
      sub: cacheStats ? `${cacheStats.active_entries} pgvector entries` : "",
      color: "text-emerald-300",
    },
    {
      label: "Fallback Rate",
      value: overview ? `${(overview.fallback_rate * 100).toFixed(1)}%` : "—",
      sub: "Auto-failover & chaos",
      color: "text-amber-300",
    },
    {
      label: "Total Spend",
      value: overview ? `₹${overview.total_cost_inr.toFixed(4)}` : "—",
      sub: `Window: ${hours}h`,
      color: "text-white",
    },
    {
      label: "PII Redacted",
      value: overview ? overview.pii_redacted_count.toString() : "—",
      sub: "Phone/Email/Aadhaar/PAN/HI",
      color: "text-rose-300",
    },
  ];

  return (
    <div className="space-y-6">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">Overview & Traces</h1>
          <p className="text-sm text-slate-400">
            Async Valkey Streams pipeline → Neon PostgreSQL trace analytics
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900 p-0.5">
            {WINDOWS.map((w) => (
              <button
                key={w.hours}
                onClick={() => setHours(w.hours)}
                className={`rounded-md px-3 py-1.5 font-mono text-xs font-medium transition ${
                  hours === w.hours ? "bg-rose-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                {w.label}
              </button>
            ))}
          </div>
          <button onClick={loadData} disabled={loading} className="console-btn-secondary py-1.5 text-xs">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* KPI Grid */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-7">
        {kpis.map((kpi) => (
          <div key={kpi.label} className="console-card p-4">
            <div className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
              {kpi.label}
            </div>
            <div className={`mt-2 font-mono text-lg font-semibold ${kpi.color}`}>{kpi.value}</div>
            <div className="mt-1 truncate text-[11px] text-slate-500">{kpi.sub}</div>
          </div>
        ))}
      </div>

      {/* Chart + Team Breakdown */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-5">
        <div className="console-card p-5 xl:col-span-2">
          <h2 className="text-sm font-semibold text-white">Latency by Team (ms)</h2>
          <p className="mb-4 text-xs text-slate-400">p50 vs p95 over the selected window</p>
          <div className="h-64 w-full">
            {teams.length === 0 ? (
              <div className="flex h-full items-center justify-center text-xs text-slate-500">
                No team telemetry yet.
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={teams} margin={{ top: 5, right: 8, left: -12, bottom: 5 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="team_name" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0f172a",
                      borderColor: "#334155",
                      borderRadius: "8px",
                      fontSize: "12px",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Bar dataKey="p50_latency_ms" name="p50 ms" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="p95_latency_ms" name="p95 ms" fill="#f43f5e" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>

        <div className="console-card overflow-hidden xl:col-span-3">
          <div className="border-b border-slate-800 px-5 py-4">
            <h2 className="text-sm font-semibold text-white">Spend & Latency by Team</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400">
                <tr>
                  <th className="px-4 py-3 font-medium">Team</th>
                  <th className="px-4 py-3 font-medium">Req</th>
                  <th className="px-4 py-3 font-medium">p50 / p95</th>
                  <th className="px-4 py-3 font-medium">Err</th>
                  <th className="px-4 py-3 font-medium">Spend / Budget (₹)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {teams.map((t) => {
                  const pct = t.budget_inr > 0 ? Math.min(100, (t.spend_inr / t.budget_inr) * 100) : 0;
                  return (
                    <tr key={t.team_id} className="hover:bg-slate-800/30">
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-100">{t.team_name}</div>
                        <div className="font-mono text-[10px] text-slate-500">{t.routing_policy}</div>
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-300">{t.requests}</td>
                      <td className="px-4 py-3 font-mono text-sky-300">
                        {Math.round(t.p50_latency_ms)} / {Math.round(t.p95_latency_ms)} ms
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-300">
                        {(t.error_rate * 100).toFixed(1)}%
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center justify-between font-mono text-[11px]">
                          <span className="text-slate-200">₹{t.spend_inr.toFixed(4)}</span>
                          <span className="text-slate-500">₹{t.budget_inr.toFixed(2)}</span>
                        </div>
                        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className={`h-full rounded-full ${pct > 85 ? "bg-rose-500" : pct > 50 ? "bg-amber-400" : "bg-emerald-500"}`}
                            style={{ width: `${Math.max(pct, t.spend_inr > 0 ? 2 : 0)}%` }}
                          />
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {teams.length === 0 && (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                      No teams found.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Recent Traces Table */}
      <div className="console-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-white">Recent Request Traces</h2>
            <p className="text-xs text-slate-400">Showing latest {traces.length} sanitized records</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
              className="console-input py-1.5 text-xs"
            >
              <option value="">All Providers</option>
              <option value="groq">groq</option>
              <option value="gemini">gemini</option>
            </select>
            <select
              value={cacheFilter}
              onChange={(e) => setCacheFilter(e.target.value)}
              className="console-input py-1.5 text-xs"
            >
              <option value="">Cache: All</option>
              <option value="true">Cache Hits</option>
              <option value="false">Cache Misses</option>
            </select>
            <select
              value={shadowFilter}
              onChange={(e) => setShadowFilter(e.target.value)}
              className="console-input py-1.5 text-xs"
            >
              <option value="false">Primary Only</option>
              <option value="true">Shadow Only</option>
              <option value="">Primary + Shadow</option>
            </select>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/60 text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Time</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Provider / Model</th>
                <th className="px-4 py-3 font-medium">Tokens</th>
                <th className="px-4 py-3 font-medium">Cost (₹)</th>
                <th className="px-4 py-3 font-medium">Latency</th>
                <th className="px-4 py-3 font-medium">Flags</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {traces.map((tr) => (
                <tr key={tr.id} className="hover:bg-slate-800/30">
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-slate-400">
                    {tr.created_at ? new Date(tr.created_at).toLocaleTimeString() : "—"}
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={`inline-flex rounded px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                        tr.status_code < 400
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-rose-500/15 text-rose-300"
                      }`}
                    >
                      {tr.status_code}
                    </span>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="font-mono text-slate-200">{tr.provider || "—"}</div>
                    <div className="font-mono text-[10px] text-slate-500">{tr.model_used || tr.model_requested}</div>
                  </td>
                  <td className="px-4 py-2.5 font-mono text-slate-300">{tr.total_tokens}</td>
                  <td className="px-4 py-2.5 font-mono text-slate-200">₹{tr.cost_inr.toFixed(6)}</td>
                  <td className="px-4 py-2.5 font-mono text-sky-300">{tr.latency_ms} ms</td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap gap-1">
                      {tr.cache_hit && (
                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                          CACHE HIT
                        </span>
                      )}
                      {tr.fallback_used && (
                        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                          FALLBACK
                        </span>
                      )}
                      {tr.pii_redacted && (
                        <span className="rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] text-rose-300">
                          PII REDACTED
                        </span>
                      )}
                      {tr.is_shadow && (
                        <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] text-indigo-300">
                          SHADOW
                        </span>
                      )}
                      {tr.error_type && (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-rose-300">
                          {tr.error_type}
                        </span>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
              {traces.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-slate-500">
                    No traces match the current filter.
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
