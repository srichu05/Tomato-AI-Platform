"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiKeyMeta, TeamRecord } from "@/lib/api";
import { LedgerNotice, SectionHeader, SegmentedControl } from "./ui";

const POLICY_OPTIONS = [
  { value: "cheapest", label: "cheapest" },
  { value: "fastest", label: "fastest" },
  { value: "best_quality", label: "best_quality" },
];

interface TeamsTabProps {
  hasAdminKey: boolean;
  onOpenAdminKey: () => void;
}

export default function TeamsTab({ hasAdminKey, onOpenAdminKey }: TeamsTabProps) {
  const [teams, setTeams] = useState<TeamRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [createOpen, setCreateOpen] = useState(false);
  const [newTeamName, setNewTeamName] = useState("");
  const [newPolicy, setNewPolicy] = useState("cheapest");
  const [newBudget, setNewBudget] = useState("100");
  const [newTokenBudget, setNewTokenBudget] = useState("1000000");
  const [newRpm, setNewRpm] = useState("60");
  const [newTopics, setNewTopics] = useState("");

  const [editTeam, setEditTeam] = useState<TeamRecord | null>(null);
  const [editPolicy, setEditPolicy] = useState("cheapest");
  const [editBudget, setEditBudget] = useState("100");
  const [editTokenBudget, setEditTokenBudget] = useState("1000000");
  const [editTopics, setEditTopics] = useState("");

  const [keysTeam, setKeysTeam] = useState<TeamRecord | null>(null);
  const [teamKeys, setTeamKeys] = useState<ApiKeyMeta[]>([]);
  const [mintRpm, setMintRpm] = useState("60");

  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const loadTeams = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.teams();
      setTeams(res.teams || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load teams");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadTeams();
  }, [loadTeams]);

  useEffect(() => {
    if (!createOpen && !editTeam && !keysTeam) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setCreateOpen(false);
        setEditTeam(null);
        setKeysTeam(null);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [createOpen, editTeam, keysTeam]);

  const ensureAdminHint = () => {
    if (!hasAdminKey) {
      setError("Enter your Admin Key in the header bar before saving control-plane changes.");
      onOpenAdminKey();
      return false;
    }
    return true;
  };

  const handleCreateTeam = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ensureAdminHint()) return;
    setError(null);
    try {
      const res = await api.createTeam({
        name: newTeamName.trim(),
        routing_policy: newPolicy,
        budget_inr: Number(newBudget) || 0,
        token_budget: Number(newTokenBudget) || 0,
        rpm_limit: Number(newRpm) || 60,
        blocked_topics: newTopics
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setRevealedKey(res.api_key);
      setCreateOpen(false);
      setNewTeamName("");
      setNewTopics("");
      await loadTeams();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create team");
    }
  };

  const openEdit = (t: TeamRecord) => {
    setEditTeam(t);
    setEditPolicy(t.routing_policy);
    setEditBudget(String(t.budget_inr));
    setEditTokenBudget(String(t.token_budget));
    setEditTopics(t.blocked_topics.join(", "));
  };

  const handleUpdateTeam = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editTeam || !ensureAdminHint()) return;
    setError(null);
    try {
      await api.updateTeam(editTeam.id, {
        routing_policy: editPolicy,
        budget_inr: Number(editBudget) || 0,
        token_budget: Number(editTokenBudget) || 0,
        blocked_topics: editTopics
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setEditTeam(null);
      await loadTeams();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update team");
    }
  };

  const openKeysDrawer = async (t: TeamRecord) => {
    setKeysTeam(t);
    setTeamKeys([]);
    try {
      const res = await api.teamKeys(t.id);
      setTeamKeys(res.keys || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load team keys");
    }
  };

  const handleMintKey = async () => {
    if (!keysTeam || !ensureAdminHint()) return;
    try {
      const res = await api.createKey(keysTeam.id, Number(mintRpm) || 60);
      setRevealedKey(res.api_key);
      const refreshed = await api.teamKeys(keysTeam.id);
      setTeamKeys(refreshed.keys || []);
      await loadTeams();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mint key");
    }
  };

  const handleRevokeKey = async (keyId: string) => {
    if (!keysTeam || !ensureAdminHint()) return;
    try {
      await api.revokeKey(keyId);
      const refreshed = await api.teamKeys(keysTeam.id);
      setTeamKeys(refreshed.keys || []);
      await loadTeams();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to revoke key");
    }
  };

  const copyKey = async () => {
    if (!revealedKey) return;
    await navigator.clipboard.writeText(revealedKey);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-8">
      <SectionHeader
        eyebrow="02 / Control Plane"
        title="Teams & Keys"
        description="Configure routing policies, ₹ spend budgets, token caps, blocked topics, and SHA-256 hashed API keys. Mutations purge Valkey cache immediately."
        actions={
          <button
            type="button"
            onClick={() => {
              if (!hasAdminKey) onOpenAdminKey();
              setCreateOpen(true);
            }}
            className="ledger-btn-primary"
          >
            + Create Team
          </button>
        }
      />

      {!hasAdminKey && (
        <LedgerNotice
          variant="warn"
          action={
            <button
              type="button"
              onClick={onOpenAdminKey}
              className="font-mono text-[11px] font-semibold uppercase tracking-[0.08em] underline underline-offset-4 hover:text-[#111111]"
            >
              Set Admin Key
            </button>
          }
        >
          Read-only mode. Enter your control-plane Admin Key to create teams, edit policies, or
          mint and revoke API keys.
        </LedgerNotice>
      )}

      {error && <LedgerNotice variant="err">{error}</LedgerNotice>}

      {revealedKey && (
        <div className="border-2 border-[#047857] bg-[#ECFDF5] p-5">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="min-w-0">
              <div className="font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#047857]">
                New API Key — Shown Once Only
              </div>
              <div className="mt-1.5 break-all font-mono text-[14px] font-semibold text-[#111111]">
                {revealedKey}
              </div>
            </div>
            <div className="flex shrink-0 gap-2">
              <button type="button" onClick={copyKey} className="ledger-btn-secondary py-1.5">
                {copied ? "Copied" : "Copy Key"}
              </button>
              <button
                type="button"
                onClick={() => setRevealedKey(null)}
                className="ledger-btn-subtle py-1.5"
              >
                Dismiss
              </button>
            </div>
          </div>
        </div>
      )}

      <section className="ledger-panel border-t-2 border-t-[#111111]">
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="border-b border-[#111111] bg-[#F6F5F1]">
              <tr className="ledger-eyebrow">
                <th className="px-6 py-3 font-medium">Team</th>
                <th className="px-4 py-3 font-medium">Policy</th>
                <th className="min-w-[190px] px-4 py-3 font-medium">Spend / Budget ₹</th>
                <th className="px-4 py-3 text-right font-medium">Token Budget</th>
                <th className="px-4 py-3 font-medium">Blocked Topics</th>
                <th className="px-4 py-3 text-right font-medium">Keys</th>
                <th className="px-6 py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E2DFD7] text-[13px]">
              {teams.map((t) => {
                const pct =
                  t.budget_inr > 0 ? Math.min(100, (t.spend_inr / t.budget_inr) * 100) : 0;
                const barFill =
                  pct > 85 ? "bg-[#D9381E]" : pct > 60 ? "bg-[#B45309]" : "bg-[#111111]";
                return (
                  <tr key={t.id} className="transition-colors hover:bg-[#F6F5F1]">
                    <td className="px-6 py-4">
                      <div className="font-semibold text-[#111111]">{t.name}</div>
                      <div className="mt-0.5 font-mono text-[10px] text-[#8A8880]">
                        {t.id.slice(0, 14)}…
                      </div>
                    </td>
                    <td className="px-4 py-4">
                      <span className="badge-neutral">{t.routing_policy}</span>
                    </td>
                    <td className="px-4 py-4">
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
                    <td className="mono-num px-4 py-4 text-right text-[12px] text-[#52524E]">
                      {t.token_budget.toLocaleString()}
                    </td>
                    <td className="px-4 py-4">
                      <div className="flex flex-wrap gap-1.5">
                        {t.blocked_topics.length === 0 ? (
                          <span className="font-mono text-[11px] text-[#8A8880]">—</span>
                        ) : (
                          t.blocked_topics.map((topic) => (
                            <span key={topic} className="badge-err">
                              {topic}
                            </span>
                          ))
                        )}
                      </div>
                    </td>
                    <td className="mono-num px-4 py-4 text-right text-[12px] font-semibold text-[#111111]">
                      {t.active_keys}
                    </td>
                    <td className="px-6 py-4">
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => openEdit(t)}
                          className="ledger-btn-subtle"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => openKeysDrawer(t)}
                          className="ledger-btn-secondary py-1.5"
                        >
                          Keys
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
              {!loading && teams.length === 0 && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-6 py-12 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]"
                  >
                    No teams configured yet
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Create Team Modal */}
      {createOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#111111]/45 p-4"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCreateOpen(false);
          }}
        >
          <form
            onSubmit={handleCreateTeam}
            className="w-full max-w-lg space-y-5 border-2 border-[#111111] bg-white p-6"
          >
            <div className="flex items-start justify-between border-b border-[#E2DFD7] pb-4">
              <div>
                <div className="ledger-eyebrow">New Allocation</div>
                <h2 className="mt-1 font-display text-[20px] font-semibold tracking-[-0.02em] text-[#111111]">
                  Create Team
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="font-mono text-[14px] text-[#8A8880] hover:text-[#111111]"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>
            <div>
              <label htmlFor="create-team-name" className="ledger-eyebrow mb-1.5 block">
                Team Name
              </label>
              <input
                id="create-team-name"
                required
                value={newTeamName}
                onChange={(e) => setNewTeamName(e.target.value)}
                className="ledger-input w-full"
                placeholder="Growth Experiments"
                autoFocus
              />
            </div>
            <div>
              <span className="ledger-eyebrow mb-1.5 block">Routing Policy</span>
              <SegmentedControl
                options={POLICY_OPTIONS}
                value={newPolicy}
                onChange={setNewPolicy}
                ariaLabel="Routing policy"
                fullWidth
              />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label htmlFor="create-team-rpm" className="ledger-eyebrow mb-1.5 block">
                  Key RPM
                </label>
                <input
                  id="create-team-rpm"
                  type="number"
                  min={1}
                  value={newRpm}
                  onChange={(e) => setNewRpm(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
              <div>
                <label htmlFor="create-team-budget" className="ledger-eyebrow mb-1.5 block">
                  Budget ₹
                </label>
                <input
                  id="create-team-budget"
                  type="number"
                  min={0}
                  step="0.01"
                  value={newBudget}
                  onChange={(e) => setNewBudget(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
              <div>
                <label htmlFor="create-team-tokens" className="ledger-eyebrow mb-1.5 block">
                  Token Cap
                </label>
                <input
                  id="create-team-tokens"
                  type="number"
                  min={0}
                  value={newTokenBudget}
                  onChange={(e) => setNewTokenBudget(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
            </div>
            <div>
              <label htmlFor="create-team-topics" className="ledger-eyebrow mb-1.5 block">
                Blocked Topics (Comma-Separated)
              </label>
              <input
                id="create-team-topics"
                value={newTopics}
                onChange={(e) => setNewTopics(e.target.value)}
                className="ledger-input w-full"
                placeholder="cryptocurrency, gambling"
              />
            </div>
            <div className="flex justify-end gap-2 border-t border-[#E2DFD7] pt-4">
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="ledger-btn-subtle"
              >
                Cancel
              </button>
              <button type="submit" className="ledger-btn-primary">
                Create & Issue Key
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Edit Team Modal */}
      {editTeam && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#111111]/45 p-4"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setEditTeam(null);
          }}
        >
          <form
            onSubmit={handleUpdateTeam}
            className="w-full max-w-lg space-y-5 border-2 border-[#111111] bg-white p-6"
          >
            <div className="flex items-start justify-between border-b border-[#E2DFD7] pb-4">
              <div>
                <div className="ledger-eyebrow">Edit Policy</div>
                <h2 className="mt-1 font-display text-[20px] font-semibold tracking-[-0.02em] text-[#111111]">
                  {editTeam.name}
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setEditTeam(null)}
                className="font-mono text-[14px] text-[#8A8880] hover:text-[#111111]"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>
            <div>
              <span className="ledger-eyebrow mb-1.5 block">Routing Policy</span>
              <SegmentedControl
                options={POLICY_OPTIONS}
                value={editPolicy}
                onChange={setEditPolicy}
                ariaLabel="Routing policy"
                fullWidth
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="edit-team-budget" className="ledger-eyebrow mb-1.5 block">
                  Budget (₹ INR)
                </label>
                <input
                  id="edit-team-budget"
                  type="number"
                  min={0}
                  step="0.01"
                  value={editBudget}
                  onChange={(e) => setEditBudget(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
              <div>
                <label htmlFor="edit-team-tokens" className="ledger-eyebrow mb-1.5 block">
                  Token Budget
                </label>
                <input
                  id="edit-team-tokens"
                  type="number"
                  min={0}
                  value={editTokenBudget}
                  onChange={(e) => setEditTokenBudget(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
            </div>
            <div>
              <label htmlFor="edit-team-topics" className="ledger-eyebrow mb-1.5 block">
                Blocked Topics (Comma-Separated)
              </label>
              <input
                id="edit-team-topics"
                value={editTopics}
                onChange={(e) => setEditTopics(e.target.value)}
                className="ledger-input w-full"
              />
            </div>
            <div className="flex justify-end gap-2 border-t border-[#E2DFD7] pt-4">
              <button
                type="button"
                onClick={() => setEditTeam(null)}
                className="ledger-btn-subtle"
              >
                Cancel
              </button>
              <button type="submit" className="ledger-btn-primary">
                Save & Purge Cache
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Manage Keys Modal */}
      {keysTeam && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#111111]/45 p-4"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setKeysTeam(null);
          }}
        >
          <div className="w-full max-w-lg space-y-5 border-2 border-[#111111] bg-white p-6">
            <div className="flex items-start justify-between border-b border-[#E2DFD7] pb-4">
              <div>
                <div className="ledger-eyebrow">Key Ledger</div>
                <h2 className="mt-1 font-display text-[20px] font-semibold tracking-[-0.02em] text-[#111111]">
                  {keysTeam.name}
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setKeysTeam(null)}
                className="font-mono text-[14px] text-[#8A8880] hover:text-[#111111]"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>

            <div className="flex items-end gap-2">
              <div className="flex-1">
                <label htmlFor="mint-rpm" className="ledger-eyebrow mb-1.5 block">
                  New Key RPM Limit
                </label>
                <input
                  id="mint-rpm"
                  type="number"
                  min={1}
                  value={mintRpm}
                  onChange={(e) => setMintRpm(e.target.value)}
                  className="ledger-input w-full font-mono tabular-nums"
                />
              </div>
              <button type="button" onClick={handleMintKey} className="ledger-btn-primary py-2.5">
                + Mint Key
              </button>
            </div>

            <div className="max-h-64 divide-y divide-[#E2DFD7] overflow-y-auto border border-[#E2DFD7]">
              {teamKeys.map((k) => (
                <div
                  key={k.id}
                  className="flex items-center justify-between gap-3 bg-white px-4 py-3 font-mono text-[12px]"
                >
                  <div className="flex min-w-0 flex-wrap items-center gap-3">
                    <span className="font-semibold text-[#111111]">{k.key_prefix}…</span>
                    <span className="tabular-nums text-[11px] text-[#8A8880]">
                      {k.rpm_limit} RPM
                    </span>
                    <span className={k.is_active ? "badge-ok" : "badge-neutral"}>
                      {k.is_active ? "ACTIVE" : "REVOKED"}
                    </span>
                  </div>
                  {k.is_active && (
                    <button
                      type="button"
                      onClick={() => handleRevokeKey(k.id)}
                      className="ledger-btn-accent px-2.5 py-1 text-[10px]"
                    >
                      Revoke
                    </button>
                  )}
                </div>
              ))}
              {teamKeys.length === 0 && (
                <div className="px-4 py-8 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-[#8A8880]">
                  No keys found
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
