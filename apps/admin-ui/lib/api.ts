export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  (process.env.NODE_ENV === "development" ? "http://localhost:8000" : "")
).replace(/\/+$/, "");

const ADMIN_KEY_STORAGE = "tomato_admin_key";

export function getAdminKey(): string {
  if (typeof window === "undefined") return "";
  return window.sessionStorage.getItem(ADMIN_KEY_STORAGE) || "";
}

export function setAdminKey(key: string): void {
  if (typeof window === "undefined") return;
  const trimmed = key.trim();
  if (trimmed) {
    window.sessionStorage.setItem(ADMIN_KEY_STORAGE, trimmed);
  } else {
    window.sessionStorage.removeItem(ADMIN_KEY_STORAGE);
  }
}

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function parseErrorMessage(resp: Response): Promise<{ message: string; code?: string }> {
  try {
    const data = await resp.json();
    const err = data?.detail?.error || data?.error;
    if (err && typeof err === "object") {
      return {
        message: String(err.message || `HTTP ${resp.status}`),
        code: err.code ? String(err.code) : undefined,
      };
    }
    if (typeof data?.detail === "string") {
      return { message: data.detail };
    }
  } catch {
    // ignore JSON parse failure
  }
  return { message: `Request failed (HTTP ${resp.status})` };
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit & { useAdminKey?: boolean } = {}
): Promise<T> {
  const { useAdminKey = false, headers: customHeaders, ...rest } = options;
  const headers = new Headers(customHeaders);
  if (rest.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (useAdminKey) {
    const adminKey = getAdminKey();
    if (adminKey) {
      headers.set("X-Admin-Key", adminKey);
    }
  }

  const resp = await fetch(`${API_BASE_URL}${path}`, {
    ...rest,
    headers,
    cache: "no-store",
  });

  if (!resp.ok) {
    const { message, code } = await parseErrorMessage(resp);
    throw new ApiError(resp.status, message, code);
  }
  return (await resp.json()) as T;
}

// --- Shared Types ---

export interface HealthData {
  status: string;
  redis: string;
  postgres: string;
  providers: string[];
  in_process_worker: boolean;
}

export interface CircuitBreakerEntry {
  state: string;
  failures: number;
  open_until: number | null;
}

export interface MetricsOverview {
  window_hours: number;
  team_id: string | null;
  total_requests: number;
  error_count: number;
  error_rate: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  total_cost_inr: number;
  total_tokens: number;
  cache_hit_rate: number;
  fallback_rate: number;
  pii_redacted_count: number;
}

export interface TeamMetricRow {
  team_id: string;
  team_name: string;
  routing_policy: string;
  requests: number;
  error_rate: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  cache_hits: number;
  total_tokens: number;
  spend_inr: number;
  budget_inr: number;
  remaining_budget_inr: number;
}

export interface TraceRow {
  id: string;
  team_id: string | null;
  api_key_id: string | null;
  route: string;
  model_requested: string;
  model_used: string;
  provider: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_inr: number;
  latency_ms: number;
  ttft_ms: number | null;
  status_code: number;
  error_type: string | null;
  cache_hit: boolean;
  fallback_used: boolean;
  pii_redacted: boolean;
  is_shadow: boolean;
  created_at: string | null;
}

export interface CacheStats {
  global: { hits: number; misses: number; hit_rate: number };
  active_entries: number;
  team?: { team_id: string; hits: number; misses: number; hit_rate: number };
}

export interface TeamRecord {
  id: string;
  name: string;
  routing_policy: string;
  budget_inr: number;
  token_budget: number;
  blocked_topics: string[];
  active_keys: number;
  spend_inr: number;
  remaining_budget_inr: number;
  total_tokens: number;
  created_at: string | null;
}

export interface ApiKeyMeta {
  id: string;
  key_prefix: string;
  rpm_limit: number;
  is_active: boolean;
  created_at: string | null;
}

export interface PromptSummary {
  id: string;
  name: string;
  description: string;
  active_version_id: string | null;
  active_version: number | null;
  active_model: string | null;
  version_count: number;
  created_at: string | null;
}

export interface PromptVersion {
  id: string;
  version: number;
  template: string;
  variables: string[];
  model: string | null;
  is_active: boolean;
  created_at: string | null;
}

export interface EvalDataset {
  id: string;
  name: string;
  item_count: number;
  items: Record<string, unknown>[];
  created_at: string | null;
}

export interface EvalMatrixRow {
  version_id: string;
  version: number;
  model: string;
  provider: string;
  accuracy: number;
  passed: number;
  total: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  total_tokens: number;
  total_cost_inr: number;
}

export interface EvalRun {
  id: string;
  prompt_id: string | null;
  prompt_name: string | null;
  dataset_id: string | null;
  dataset_name: string | null;
  status: string;
  config: { version_ids?: string[]; models?: string[] };
  results: { dataset_name?: string; matrix?: EvalMatrixRow[]; error?: string };
  created_at: string | null;
}

export interface MockOrder {
  order_id: string;
  customer_name: string;
  status: string;
  total_inr: number;
  delivered_at: string | null;
  items: { name: string; qty: number; price_inr: number }[];
  refund_status: string;
}

export interface AgentResponse {
  reply: string;
  tool_calls: { tool: string; arguments: Record<string, unknown>; result: Record<string, unknown> }[];
  order_updated: boolean;
  turns: number;
  gateway_traces: {
    id: string;
    provider: string;
    model_used: string;
    total_tokens: number;
    cost_inr: number;
    latency_ms: number;
    status_code: number;
    created_at: string | null;
  }[];
}

export interface ShadowBucket {
  count: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  avg_cost_inr: number;
  total_cost_inr: number;
  error_rate: number;
}

export interface ShadowReport {
  window_hours: number;
  team_id: string | null;
  primary: ShadowBucket;
  shadow: ShadowBucket;
  by_model: (ShadowBucket & { is_shadow: boolean; provider: string; model_used: string })[];
}

export interface GatewayTestResult {
  status: number;
  latencyClientMs: number;
  headers: Record<string, string>;
  body: unknown;
}

// --- API Helpers ---

export const api = {
  health: () => apiFetch<HealthData>("/health"),
  circuitBreakers: () => apiFetch<{ providers: Record<string, CircuitBreakerEntry> }>("/api/circuit-breakers"),

  overview: (hours: number) => apiFetch<MetricsOverview>(`/api/metrics/overview?hours=${hours}`),
  teamMetrics: (hours: number) => apiFetch<{ teams: TeamMetricRow[] }>(`/api/metrics/teams?hours=${hours}`),
  cacheStats: () => apiFetch<CacheStats>("/api/cache/stats"),
  traces: (params: Record<string, string>) => {
    const qs = new URLSearchParams(params).toString();
    return apiFetch<{ count: number; traces: TraceRow[] }>(`/api/traces${qs ? `?${qs}` : ""}`);
  },

  teams: () => apiFetch<{ teams: TeamRecord[] }>("/api/teams"),
  createTeam: (body: {
    name: string;
    routing_policy: string;
    budget_inr: number;
    token_budget: number;
    blocked_topics: string[];
    rpm_limit: number;
  }) => apiFetch<{ id: string; api_key: string; key_prefix: string }>("/api/teams", {
    method: "POST",
    body: JSON.stringify(body),
    useAdminKey: true,
  }),
  updateTeam: (
    teamId: string,
    body: { routing_policy?: string; budget_inr?: number; token_budget?: number; blocked_topics?: string[] }
  ) => apiFetch<TeamRecord>(`/api/teams/${teamId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
    useAdminKey: true,
  }),
  teamKeys: (teamId: string) => apiFetch<{ keys: ApiKeyMeta[] }>(`/api/teams/${teamId}/keys`),
  createKey: (teamId: string, rpm_limit: number) =>
    apiFetch<{ id: string; api_key: string; key_prefix: string; rpm_limit: number }>(`/api/teams/${teamId}/keys`, {
      method: "POST",
      body: JSON.stringify({ rpm_limit }),
      useAdminKey: true,
    }),
  revokeKey: (keyId: string) =>
    apiFetch<{ id: string; revoked: boolean }>(`/api/keys/${keyId}`, {
      method: "DELETE",
      useAdminKey: true,
    }),

  prompts: () => apiFetch<{ prompts: PromptSummary[] }>("/api/prompts"),
  promptVersions: (promptId: string) =>
    apiFetch<{ versions: PromptVersion[] }>(`/api/prompts/${promptId}/versions`),
  createPromptVersion: (promptId: string, body: { template: string; model?: string }) =>
    apiFetch<PromptVersion>(`/api/prompts/${promptId}/versions`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  promotePrompt: (promptId: string, version_id: string) =>
    apiFetch<{ promoted: boolean; version: number }>(`/api/prompts/${promptId}/promote`, {
      method: "POST",
      body: JSON.stringify({ version_id }),
    }),
  datasets: () => apiFetch<{ datasets: EvalDataset[] }>("/api/evals/datasets"),
  evalRuns: () => apiFetch<{ runs: EvalRun[] }>("/api/evals/runs"),
  evalRun: (runId: string) => apiFetch<EvalRun>(`/api/evals/runs/${runId}`),
  triggerEval: (body: { prompt_id: string; dataset_id: string; version_ids: string[]; models: string[] }) =>
    apiFetch<{ run_id: string; status: string }>("/api/evals/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  orders: () => apiFetch<{ orders: MockOrder[] }>("/api/orders"),
  runRefundAgent: (body: { message: string; order_id?: string }) =>
    apiFetch<AgentResponse>("/api/agent/refund", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  shadowReport: (hours: number) => apiFetch<ShadowReport>(`/api/shadow/report?hours=${hours}`),
  mintEvalKey: (body: { rpm?: number; budget_inr?: number; blocked_topics?: string[] }) =>
    apiFetch<{ api_key: string }>("/api/eval/team", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  async testGateway(params: {
    apiKey: string;
    model: string;
    prompt: string;
    temperature: number;
    chaosProvider: string;
    shadowModel: string;
    cacheBypass: boolean;
  }): Promise<GatewayTestResult> {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${params.apiKey.trim()}`,
      "Content-Type": "application/json",
    };
    if (params.chaosProvider) {
      headers["X-Tomato-Chaos"] = `fail-provider=${params.chaosProvider}`;
    }
    if (params.shadowModel) {
      headers["X-Tomato-Shadow-Model"] = params.shadowModel;
    }
    if (params.cacheBypass) {
      headers["X-Tomato-Cache"] = "bypass";
    }

    const start = performance.now();
    const resp = await fetch(`${API_BASE_URL}/v1/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: params.model,
        temperature: params.temperature,
        messages: [{ role: "user", content: params.prompt }],
        max_tokens: 256,
      }),
      cache: "no-store",
    });
    const latencyClientMs = Math.round(performance.now() - start);

    const pickedHeaders: Record<string, string> = {};
    [
      "x-tomato-provider",
      "x-tomato-model",
      "x-tomato-fallback",
      "x-tomato-latency-ms",
      "x-tomato-cost-inr",
      "x-tomato-cache",
      "x-tomato-cache-similarity",
      "x-tomato-pii-redacted",
      "x-tomato-schema-repaired",
      "retry-after",
    ].forEach((name) => {
      const val = resp.headers.get(name);
      if (val !== null) pickedHeaders[name] = val;
    });

    let body: unknown = null;
    try {
      body = await resp.json();
    } catch {
      body = await resp.text();
    }
    return { status: resp.status, latencyClientMs, headers: pickedHeaders, body };
  },
};
