"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Check, Copy, Edit3, KeyRound, Plus, Trash2, X } from "lucide-react";
import { api, ApiKeyMeta, TeamRecord } from "@/lib/api";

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

  const ensureAdminHint = () => {
    if (!hasAdminKey) {
      setError("Enter your Admin Key in the top-right bar before making control-plane changes.");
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
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">Teams & Routing Policies</h1>
          <p className="text-sm text-slate-400">
            Policy, budget, blocked-topic edits and key revocations purge Valkey cache immediately.
          </p>
        </div>
        <button
          onClick={() => {
            if (!hasAdminKey) onOpenAdminKey();
            setCreateOpen(true);
          }}
          className="console-btn-primary"
        >
          <Plus className="h-4 w-4" />
          Create Team
        </button>
      </div>

      {!hasAdminKey && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
          <span>Read-only mode. Set your Control Plane Admin Key to create/edit teams or mint/revoke keys.</span>
          <button onClick={onOpenAdminKey} className="font-semibold underline hover:text-white">
            Set Admin Key
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* One-time API key banner */}
      {revealedKey && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-semibold uppercase tracking-wide text-emerald-300">
                New API Key (Shown Once — Copy Now)
              </div>
              <div className="mt-1 break-all font-mono text-sm text-white">{revealedKey}</div>
            </div>
            <div className="flex gap-2">
              <button onClick={copyKey} className="console-btn-secondary py-1.5 text-xs">
                {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "Copied" : "Copy"}
              </button>
              <button onClick={() => setRevealedKey(null)} className="console-btn-secondary py-1.5 text-xs">
                Dismiss
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="console-card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/60 text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Team</th>
                <th className="px-4 py-3 font-medium">Policy</th>
                <th className="px-4 py-3 font-medium">Spend / Budget (₹)</th>
                <th className="px-4 py-3 font-medium">Token Budget</th>
                <th className="px-4 py-3 font-medium">Blocked Topics</th>
                <th className="px-4 py-3 font-medium">Keys</th>
                <th className="px-4 py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {teams.map((t) => (
                <tr key={t.id} className="hover:bg-slate-800/30">
                  <td className="px-4 py-3">
                    <div className="font-medium text-white">{t.name}</div>
                    <div className="font-mono text-[10px] text-slate-500">{t.id.slice(0, 12)}…</div>
                  </td>
                  <td className="px-4 py-3">
                    <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[11px] text-sky-300">
                      {t.routing_policy}
                    </span>
                  </td>
                  <td className="px-4 py-3 font-mono text-slate-200">
                    ₹{t.spend_inr.toFixed(4)} / ₹{t.budget_inr.toFixed(2)}
                  </td>
                  <td className="px-4 py-3 font-mono text-slate-300">
                    {t.token_budget.toLocaleString()}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1">
                      {t.blocked_topics.length === 0 ? (
                        <span className="text-slate-500">None</span>
                      ) : (
                        t.blocked_topics.map((topic) => (
                          <span
                            key={topic}
                            className="rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] text-rose-300"
                          >
                            {topic}
                          </span>
                        ))
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-slate-200">{t.active_keys}</td>
                  <td className="px-4 py-3">
                    <div className="flex justify-end gap-1.5">
                      <button
                        onClick={() => openEdit(t)}
                        className="console-btn-secondary px-2.5 py-1.5 text-xs"
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                        Edit
                      </button>
                      <button
                        onClick={() => openKeysDrawer(t)}
                        className="console-btn-secondary px-2.5 py-1.5 text-xs"
                      >
                        <KeyRound className="h-3.5 w-3.5" />
                        Keys
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {!loading && teams.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-slate-500">
                    No teams configured yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Create Team Modal */}
      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form onSubmit={handleCreateTeam} className="console-card w-full max-w-md space-y-4 p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-white">Create Team</h3>
              <button type="button" onClick={() => setCreateOpen(false)} className="text-slate-400 hover:text-white">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Team Name</label>
              <input required value={newTeamName} onChange={(e) => setNewTeamName(e.target.value)} className="console-input w-full" placeholder="e.g. Growth Experiments" />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs text-slate-400">Routing Policy</label>
                <select value={newPolicy} onChange={(e) => setNewPolicy(e.target.value)} className="console-input w-full">
                  <option value="cheapest">cheapest</option>
                  <option value="fastest">fastest</option>
                  <option value="best_quality">best_quality</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs text-slate-400">Initial Key RPM</label>
                <input type="number" min={1} value={newRpm} onChange={(e) => setNewRpm(e.target.value)} className="console-input w-full font-mono" />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs text-slate-400">Budget (₹ INR)</label>
                <input type="number" min={0} step="0.01" value={newBudget} onChange={(e) => setNewBudget(e.target.value)} className="console-input w-full font-mono" />
              </div>
              <div>
                <label className="mb-1 block text-xs text-slate-400">Token Budget</label>
                <input type="number" min={0} value={newTokenBudget} onChange={(e) => setNewTokenBudget(e.target.value)} className="console-input w-full font-mono" />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Blocked Topics (comma-separated)</label>
              <input value={newTopics} onChange={(e) => setNewTopics(e.target.value)} className="console-input w-full" placeholder="cryptocurrency, gambling" />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setCreateOpen(false)} className="console-btn-secondary">Cancel</button>
              <button type="submit" className="console-btn-primary">Create & Issue Key</button>
            </div>
          </form>
        </div>
      )}

      {/* Edit Team Modal */}
      {editTeam && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form onSubmit={handleUpdateTeam} className="console-card w-full max-w-md space-y-4 p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-white">Edit {editTeam.name}</h3>
              <button type="button" onClick={() => setEditTeam(null)} className="text-slate-400 hover:text-white">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Routing Policy</label>
              <select value={editPolicy} onChange={(e) => setEditPolicy(e.target.value)} className="console-input w-full">
                <option value="cheapest">cheapest</option>
                <option value="fastest">fastest</option>
                <option value="best_quality">best_quality</option>
              </select>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs text-slate-400">Budget (₹ INR)</label>
                <input type="number" min={0} step="0.01" value={editBudget} onChange={(e) => setEditBudget(e.target.value)} className="console-input w-full font-mono" />
              </div>
              <div>
                <label className="mb-1 block text-xs text-slate-400">Token Budget</label>
                <input type="number" min={0} value={editTokenBudget} onChange={(e) => setEditTokenBudget(e.target.value)} className="console-input w-full font-mono" />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Blocked Topics (comma-separated)</label>
              <input value={editTopics} onChange={(e) => setEditTopics(e.target.value)} className="console-input w-full" />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setEditTeam(null)} className="console-btn-secondary">Cancel</button>
              <button type="submit" className="console-btn-primary">Save & Invalidate Cache</button>
            </div>
          </form>
        </div>
      )}

      {/* Manage Keys Modal */}
      {keysTeam && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="console-card w-full max-w-lg space-y-4 p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-white">API Keys — {keysTeam.name}</h3>
              <button onClick={() => setKeysTeam(null)} className="text-slate-400 hover:text-white">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex items-end gap-2">
              <div className="flex-1">
                <label className="mb-1 block text-xs text-slate-400">New Key RPM Limit</label>
                <input type="number" min={1} value={mintRpm} onChange={(e) => setMintRpm(e.target.value)} className="console-input w-full font-mono" />
              </div>
              <button onClick={handleMintKey} className="console-btn-primary">
                <Plus className="h-4 w-4" />
                Mint Key
              </button>
            </div>
            <div className="max-h-64 divide-y divide-slate-800 overflow-y-auto rounded-lg border border-slate-800">
              {teamKeys.map((k) => (
                <div key={k.id} className="flex items-center justify-between gap-2 px-3 py-2.5 text-xs">
                  <div>
                    <span className="font-mono text-slate-200">{k.key_prefix}…</span>
                    <span className="ml-2 font-mono text-slate-500">{k.rpm_limit} RPM</span>
                    <span
                      className={`ml-2 rounded px-1.5 py-0.5 text-[10px] ${
                        k.is_active ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-800 text-slate-500"
                      }`}
                    >
                      {k.is_active ? "active" : "revoked"}
                    </span>
                  </div>
                  {k.is_active && (
                    <button
                      onClick={() => handleRevokeKey(k.id)}
                      className="inline-flex items-center gap-1 rounded px-2 py-1 text-rose-300 hover:bg-rose-500/15"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Revoke
                    </button>
                  )}
                </div>
              ))}
              {teamKeys.length === 0 && (
                <div className="px-3 py-6 text-center text-xs text-slate-500">No keys found.</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
