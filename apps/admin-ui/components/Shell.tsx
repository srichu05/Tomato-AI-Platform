"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  FlaskConical,
  KeyRound,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import {
  api,
  API_BASE_URL,
  CircuitBreakerEntry,
  getAdminKey,
  HealthData,
  setAdminKey,
} from "@/lib/api";
import OverviewTab from "./OverviewTab";
import TeamsTab from "./TeamsTab";
import PromptsTab from "./PromptsTab";
import AgentTab from "./AgentTab";
import ShadowPlaygroundTab from "./ShadowPlaygroundTab";

type TabId = "overview" | "teams" | "prompts" | "agent" | "playground";

const NAV_ITEMS: { id: TabId; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "overview", label: "Overview & Traces", icon: Activity },
  { id: "teams", label: "Teams & Policies", icon: Layers },
  { id: "prompts", label: "Prompts & Evals", icon: FlaskConical },
  { id: "agent", label: "Refund Agent", icon: Bot },
  { id: "playground", label: "Shadow & Playground", icon: Sparkles },
];

export default function Shell() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [health, setHealth] = useState<HealthData | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [breakers, setBreakers] = useState<Record<string, CircuitBreakerEntry>>({});
  const [adminKeyModal, setAdminKeyModal] = useState(false);
  const [adminKeyInput, setAdminKeyInput] = useState("");
  const [hasAdminKey, setHasAdminKey] = useState(false);

  useEffect(() => {
    const existing = getAdminKey();
    setHasAdminKey(Boolean(existing));
    setAdminKeyInput(existing);
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      const [h, cb] = await Promise.all([api.health(), api.circuitBreakers()]);
      setHealth(h);
      setHealthError(null);
      setBreakers(cb.providers || {});
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Gateway unreachable");
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    const timer = setInterval(refreshStatus, 20000);
    return () => clearInterval(timer);
  }, [refreshStatus]);

  const handleSaveAdminKey = () => {
    setAdminKey(adminKeyInput);
    setHasAdminKey(Boolean(adminKeyInput.trim()));
    setAdminKeyModal(false);
  };

  const cbBadgeColor = (state: string) => {
    if (state === "closed") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
    if (state === "half_open") return "border-amber-500/30 bg-amber-500/10 text-amber-300";
    return "border-rose-500/30 bg-rose-500/10 text-rose-300";
  };

  return (
    <div className="flex min-h-screen flex-col bg-[#070b14] text-slate-100 lg:flex-row">
      {/* Sidebar */}
      <aside className="flex w-full flex-col border-b border-slate-800 bg-slate-950/90 lg:min-h-screen lg:w-64 lg:border-b-0 lg:border-r">
        <div className="flex items-center gap-3 border-b border-slate-800 px-5 py-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-600 font-bold text-white shadow-lg shadow-rose-900/40">
            T
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-white">Tomato AI Platform</div>
            <div className="font-mono text-[11px] text-slate-400">LLM Gateway Console</div>
          </div>
        </div>

        <nav className="flex gap-1 overflow-x-auto p-3 lg:flex-1 lg:flex-col lg:gap-1.5">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={`flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2.5 text-left text-sm font-medium transition ${
                  active
                    ? "bg-rose-600/15 text-rose-300 ring-1 ring-inset ring-rose-500/30"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-100"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>

        <div className="hidden border-t border-slate-800 px-5 py-3 text-[11px] text-slate-500 lg:block">
          <div className="flex items-center gap-1.5 text-slate-400">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            <span>PII redaction active</span>
          </div>
          <div className="mt-1 truncate font-mono" title={API_BASE_URL}>
            {API_BASE_URL}
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Bar */}
        <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-[#070b14]/90 px-4 py-3 backdrop-blur sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            {/* Gateway Health */}
            <div
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 font-mono text-xs ${
                health?.status === "ok"
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-rose-500/30 bg-rose-500/10 text-rose-300"
              }`}
              title={healthError || "Neon PostgreSQL + Aiven Valkey status"}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  health?.status === "ok" ? "bg-emerald-400" : "bg-rose-400"
                }`}
              />
              {health ? (
                <span>
                  GW OK · PG:{health.postgres} · Valkey:{health.redis}
                </span>
              ) : (
                <span>{healthError ? "GW Offline" : "Checking…"}</span>
              )}
            </div>

            {/* Circuit Breaker Pills */}
            {Object.entries(breakers).map(([provider, entry]) => (
              <span
                key={provider}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-xs ${cbBadgeColor(entry.state)}`}
                title={`Failures: ${entry.failures}`}
              >
                <span className="uppercase">{provider}</span>
                <span className="opacity-75">·</span>
                <span>{entry.state}</span>
                {entry.failures > 0 && <span className="opacity-80">({entry.failures})</span>}
              </span>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={refreshStatus}
              className="console-btn-secondary px-2.5 py-1.5 text-xs"
              title="Refresh health & circuit breakers"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => setAdminKeyModal(true)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                hasAdminKey
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                  : "border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700"
              }`}
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span>{hasAdminKey ? "Admin Key Set" : "Admin Key"}</span>
            </button>
          </div>
        </header>

        {/* Active View */}
        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          {activeTab === "overview" && <OverviewTab />}
          {activeTab === "teams" && (
            <TeamsTab hasAdminKey={hasAdminKey} onOpenAdminKey={() => setAdminKeyModal(true)} />
          )}
          {activeTab === "prompts" && <PromptsTab />}
          {activeTab === "agent" && <AgentTab />}
          {activeTab === "playground" && <ShadowPlaygroundTab />}
        </main>
      </div>

      {/* Admin Key Modal (sessionStorage only) */}
      {adminKeyModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="console-card w-full max-w-md p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-white">Control Plane Admin Key</h3>
              <button
                onClick={() => setAdminKeyModal(false)}
                className="text-slate-400 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-2 text-xs text-slate-400">
              Required only for mutating team/key endpoints (<code className="font-mono text-slate-300">POST/PATCH/DELETE</code>).
              Stored in <code className="font-mono text-slate-300">sessionStorage</code> for this browser tab only — never hardcoded.
            </p>
            <input
              type="password"
              value={adminKeyInput}
              onChange={(e) => setAdminKeyInput(e.target.value)}
              placeholder="Paste ADMIN_API_KEY"
              className="console-input mt-4 w-full font-mono"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => {
                  setAdminKeyInput("");
                  setAdminKey("");
                  setHasAdminKey(false);
                  setAdminKeyModal(false);
                }}
                className="console-btn-secondary"
              >
                Clear
              </button>
              <button onClick={handleSaveAdminKey} className="console-btn-primary">
                Save Key
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
