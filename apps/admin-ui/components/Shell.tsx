"use client";

import { useCallback, useEffect, useState } from "react";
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

const NAV_ITEMS: { id: TabId; code: string; label: string }[] = [
  { id: "overview", code: "01", label: "Overview" },
  { id: "teams", code: "02", label: "Teams & Keys" },
  { id: "prompts", code: "03", label: "Prompts & Evals" },
  { id: "agent", code: "04", label: "Refund Agent" },
  { id: "playground", code: "05", label: "Playground & Shadow" },
];

function TomatoRouterMark() {
  return (
    <svg
      viewBox="0 0 28 28"
      width="24"
      height="24"
      aria-hidden="true"
      className="shrink-0"
    >
      <circle cx="14" cy="14" r="12" fill="none" stroke="#111111" strokeWidth="1.5" />
      <line x1="2.5" y1="14" x2="10" y2="14" stroke="#111111" strokeWidth="1.5" />
      <circle cx="12.8" cy="14" r="2.8" fill="#D9381E" />
      <path
        d="M15.4 12.6L22.5 8.8M15.4 15.4L22.5 19.2"
        stroke="#111111"
        strokeWidth="1.4"
        strokeLinecap="square"
      />
      <circle cx="22.8" cy="8.6" r="1.4" fill="#111111" />
      <circle cx="22.8" cy="19.4" r="1.4" fill="#111111" />
    </svg>
  );
}

export default function Shell() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [health, setHealth] = useState<HealthData | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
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
    setRefreshing(true);
    try {
      const [h, cb] = await Promise.all([api.health(), api.circuitBreakers()]);
      setHealth(h);
      setHealthError(null);
      setBreakers(cb.providers || {});
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Gateway unreachable");
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    const timer = setInterval(refreshStatus, 20000);
    return () => clearInterval(timer);
  }, [refreshStatus]);

  useEffect(() => {
    if (!adminKeyModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setAdminKeyModal(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [adminKeyModal]);

  const handleSaveAdminKey = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setAdminKey(adminKeyInput);
    setHasAdminKey(Boolean(adminKeyInput.trim()));
    setAdminKeyModal(false);
  };

  const breakerEntries = Object.entries(breakers);
  const statusColor = (val: string) =>
    val === "ok" || val === "closed"
      ? "text-[#047857]"
      : val === "half_open"
        ? "text-[#B45309]"
        : "text-[#B91C1C]";

  return (
    <div className="flex min-h-screen flex-col bg-[#F6F5F1] text-[#111111]">
      {/* Sticky 2-Tier Editorial Top Header */}
      <header className="sticky top-0 z-30 border-b border-[#E2DFD7] bg-[#F6F5F1]/90 backdrop-blur">
        {/* Tier 1: Wordmark + Live Status Ledger + Admin Key */}
        <div className="mx-auto flex h-14 max-w-[1380px] items-center justify-between gap-4 px-6">
          <div className="flex min-w-0 items-center gap-3">
            <TomatoRouterMark />
            <div className="flex items-baseline gap-2.5 whitespace-nowrap">
              <span className="font-display text-[15px] font-bold uppercase tracking-[0.04em] text-[#111111]">
                TOMATO AI
              </span>
              <span className="hidden text-[#E2DFD7] sm:inline" aria-hidden="true">
                /
              </span>
              <span className="hidden font-mono text-[10px] uppercase tracking-[0.14em] text-[#8A8880] sm:inline">
                LLM Gateway Ledger
              </span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {/* Live Status Ledger */}
            <div
              className="hidden items-center gap-2 font-mono text-[11px] uppercase tracking-[0.05em] text-[#52524E] xl:flex"
              title={healthError || "Live infrastructure & circuit breaker state"}
            >
              <span
                className={`inline-block h-1.5 w-1.5 rounded-full ${
                  health?.status === "ok"
                    ? "bg-[#047857]"
                    : healthError
                      ? "bg-[#D9381E]"
                      : "bg-[#8A8880]"
                }`}
                aria-hidden="true"
              />
              {health ? (
                <span className="whitespace-nowrap">
                  GW:<span className={`font-semibold ${statusColor(health.status)}`}>{health.status}</span>
                  <span className="mx-2 text-[#8A8880]">·</span>
                  PG:<span className={`font-semibold ${statusColor(health.postgres)}`}>{health.postgres}</span>
                  <span className="mx-2 text-[#8A8880]">·</span>
                  VALKEY:<span className={`font-semibold ${statusColor(health.redis)}`}>{health.redis}</span>
                  {breakerEntries.map(([provider, entry]) => (
                    <span key={provider}>
                      <span className="mx-2 text-[#8A8880]">·</span>
                      {provider.toUpperCase()}:
                      <span className={`font-semibold ${statusColor(entry.state)}`}>
                        {entry.state.replace("_", "-")}
                      </span>
                      {entry.failures > 0 && (
                        <span className="ml-0.5 text-[#B45309]">({entry.failures})</span>
                      )}
                    </span>
                  ))}
                </span>
              ) : (
                <span className={healthError ? "font-semibold text-[#B91C1C]" : "text-[#8A8880]"}>
                  {healthError ? "GW:OFFLINE" : "GW:CHECKING"}
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={refreshStatus}
              disabled={refreshing}
              className="ledger-btn-subtle px-2 py-1.5"
              title="Refresh gateway health"
              aria-label="Refresh status"
            >
              {refreshing ? "..." : "SYNC"}
            </button>

            <button
              type="button"
              onClick={() => setAdminKeyModal(true)}
              className={
                hasAdminKey
                  ? "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[2px] border border-[#047857] bg-[#ECFDF5] px-3 py-1.5 font-mono text-[11px] font-medium uppercase tracking-[0.08em] text-[#047857] transition-colors hover:bg-[#D1FAE5]"
                  : "ledger-btn-secondary py-1.5"
              }
            >
              <span>{hasAdminKey ? "Admin Key: Set" : "Admin Key"}</span>
            </button>
          </div>
        </div>

        {/* Tier 2: Text-Only Numbered Horizontal Nav Strip */}
        <div className="border-t border-[#E2DFD7]">
          <nav
            aria-label="Primary navigation"
            className="mx-auto flex max-w-[1380px] gap-6 overflow-x-auto px-6"
          >
            {NAV_ITEMS.map((item) => {
              const active = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveTab(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`relative shrink-0 whitespace-nowrap py-3 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors ${
                    active
                      ? "font-semibold text-[#111111]"
                      : "font-medium text-[#8A8880] hover:text-[#111111]"
                  }`}
                >
                  <span className={active ? "text-[#D9381E]" : "text-[#8A8880]"}>{item.code}</span>{" "}
                  <span>{item.label}</span>
                  {active && (
                    <span
                      className="absolute bottom-0 left-0 right-0 h-[2px] bg-[#D9381E]"
                      aria-hidden="true"
                    />
                  )}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      {/* Main Workspace */}
      <main className="mx-auto w-full max-w-[1380px] flex-1 px-6 py-8">
        {activeTab === "overview" && (
          <OverviewTab health={health} healthError={healthError} breakers={breakers} />
        )}
        {activeTab === "teams" && (
          <TeamsTab hasAdminKey={hasAdminKey} onOpenAdminKey={() => setAdminKeyModal(true)} />
        )}
        {activeTab === "prompts" && <PromptsTab />}
        {activeTab === "agent" && <AgentTab />}
        {activeTab === "playground" && <ShadowPlaygroundTab />}
      </main>

      {/* Minimal Editorial Footer */}
      <footer className="border-t border-[#E2DFD7] bg-[#F6F5F1]">
        <div className="mx-auto flex max-w-[1380px] flex-wrap items-center justify-between gap-2 px-6 py-4 font-mono text-[10px] uppercase tracking-[0.1em] text-[#8A8880]">
          <span className="inline-flex items-center gap-2">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#047857]" aria-hidden="true" />
            PII Redaction Active (Phone / Email / Aadhaar / PAN / Hindi)
          </span>
          <span className="tabular-nums" title={API_BASE_URL || "Same-origin proxy"}>
            API {API_BASE_URL || "same-origin"}
          </span>
        </div>
      </footer>

      {/* Admin Key Modal (sessionStorage only) */}
      {adminKeyModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#111111]/45 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="admin-key-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setAdminKeyModal(false);
          }}
        >
          <form
            onSubmit={handleSaveAdminKey}
            className="w-full max-w-md border-2 border-[#111111] bg-white p-6"
          >
            <div className="flex items-start justify-between gap-4 border-b border-[#E2DFD7] pb-4">
              <div>
                <div className="ledger-eyebrow">Control Plane Auth</div>
                <h2
                  id="admin-key-title"
                  className="mt-1 font-display text-[20px] font-semibold tracking-[-0.02em] text-[#111111]"
                >
                  Admin Key
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setAdminKeyModal(false)}
                className="font-mono text-[14px] text-[#8A8880] hover:text-[#111111]"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>
            <p className="mt-4 text-[13px] leading-relaxed text-[#52524E]">
              Required only for mutating team and key endpoints (
              <code className="font-mono text-[12px] text-[#111111]">POST / PATCH / DELETE</code>).
              Stored strictly in{" "}
              <code className="font-mono text-[12px] text-[#111111]">sessionStorage</code> for this
              browser tab.
            </p>
            <label htmlFor="admin-key-input" className="ledger-eyebrow mt-5 block">
              ADMIN_API_KEY
            </label>
            <input
              id="admin-key-input"
              type="password"
              value={adminKeyInput}
              onChange={(e) => setAdminKeyInput(e.target.value)}
              placeholder="Paste admin key"
              autoFocus
              className="ledger-input mt-1.5 w-full font-mono"
            />
            <div className="mt-6 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setAdminKeyInput("");
                  setAdminKey("");
                  setHasAdminKey(false);
                  setAdminKeyModal(false);
                }}
                className="ledger-btn-subtle"
              >
                Clear Key
              </button>
              <button type="submit" className="ledger-btn-primary">
                Save Key
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
