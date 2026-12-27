# ARCHITECTURE.md — Tomato AI Platform

Technical architecture, data model, engineering trade-offs, and walkthrough reference for Tomato's internal LLM gateway and control plane.

---

## 1. System Architecture

```mermaid
flowchart TB
    Browser["Incognito Browser"] --> Vercel
    Client["Product Teams / Eval Suite"] --> Vercel
    Cron["cron-job.org (every 10 min)"] -->|"GET /health"| Vercel

    subgraph Vercel["Single Live URL — Vercel Free (apps/admin-ui)"]
        UI["Next.js 15 Swiss Editorial UI\n(same-origin requests)"]
        Proxy["Streaming Proxy (lib/proxy.ts)\n/v1/*, /api/*, /health\nunbuffered SSE · maxDuration=60"]
    end

    UI --> Proxy
    Proxy -->|"GATEWAY_ORIGIN\n(Render Free)"| GW
    Agent["Refund Reference Agent\n(apps/refund_agent)"] -->|"Strictly via /v1/chat/completions"| GW

    subgraph GW["Gateway & Control Plane (FastAPI on Render Free)"]
        Hot["Hot Path: Auth → RPM/Budget → Blocked Topics → PII Redact → Cache → Routing/Chaos/CB/Retry → Schema Repair"]
        CP["Control Plane API\n(/api/teams, /api/prompts, /api/evals, /api/metrics, /api/agent)"]
    end

    Hot <-->|"Key cache, RPM, Budgets, CB State, Cache stats"| Valkey["Aiven Valkey Free\n(TLS rediss://)"]
    Hot -.->|"Fire-and-forget XADD (tomato:traces)"| Valkey
    Hot <-->|"Isolated pgvector lookup / async store"| Neon["Neon PostgreSQL + pgvector\n(9 tables)"]
    Hot -->|"Shared httpx.AsyncClient (100/20)"| Groq["Groq API\n(openai/gpt-oss-20b / 120b)"]
    Hot -->|"Shared httpx.AsyncClient (100/20)"| Gemini["Google Gemini API\n(gemini-3.5-flash-lite +\ngemini-embedding-001 @ 768)"]

    Valkey -->|"XREADGROUP COUNT 50 BLOCK 5000"| Worker["Trace Worker\n(services/worker/main.py)\nIn-process or standalone"]
    Worker -->|"Batched executemany + XACK"| Neon

    CP <--> Neon
    CP <-->|"Invalidate apikey:* / refresh prompt:active:*"| Valkey
    Eval["Eval Runner\n(services/worker/eval_runner.py)"] -->|"202 background matrix"| Neon
    Agent <-->|"mock_orders tools"| Neon
    MCP["Bonus MCP Server\n(services/mcp_server/server.py)"] --> Neon
    MCP --> Valkey
```

---

## 2. Data Model

### Neon PostgreSQL + `pgvector` — 9 Tables (`db/schema.sql`)

| # | Table | Purpose | Key Columns & Indexes |
|---|---|---|---|
| 1 | `teams` | Tenant policy & budget config | `id UUID PK`, `name`, `routing_policy`, `budget_inr NUMERIC(12,4)`, `token_budget BIGINT`, `blocked_topics JSONB` |
| 2 | `api_keys` | Hashed Bearer credentials | `id UUID PK`, `team_id FK ON DELETE CASCADE`, `key_hash TEXT UNIQUE` (SHA-256 only), `key_prefix`, `rpm_limit INT`, `is_active BOOL` |
| 3 | `prompts` | Logical prompt registry | `id UUID PK`, `name UNIQUE`, `active_version_id UUID NULL` (zero-deploy pointer) |
| 4 | `prompt_versions` | Immutable versioned templates | `id UUID PK`, `prompt_id FK ON DELETE CASCADE`, `version INT`, `template`, `variables JSONB`, `model`, `UNIQUE(prompt_id, version)` |
| 5 | `eval_datasets` | Evaluation test cases | `id UUID PK`, `name`, `items JSONB` (`variables`, `expected_keywords` / `expected_json_keys`) |
| 6 | `eval_runs` | Background comparison matrices | `id UUID PK`, `prompt_id FK`, `dataset_id FK`, `status`, `config JSONB`, `results JSONB` |
| 7 | `semantic_cache` | Team-isolated vector cache | `id UUID PK`, `team_id FK ON DELETE CASCADE`, `system_prompt_hash`, `embedding vector(768)`, `response_json JSONB`, `expires_at`; **HNSW cosine index** + `(team_id, system_prompt_hash, expires_at)` |
| 8 | `traces` | Async observability ledger | `id UUID PK`, `team_id FK ON DELETE SET NULL`, `api_key_id`, `route`, `provider`, `model_used`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_inr NUMERIC(12,6)`, `latency_ms`, `ttft_ms`, `status_code`, `error_type`, `cache_hit`, `fallback_used`, `pii_redacted`, `is_shadow`, `created_at` |
| 9 | `mock_orders` | Reference refund agent DB | `order_id TEXT PK`, `customer_name`, `status`, `total_inr`, `delivered_at`, `items JSONB`, `refund_status` |

### Aiven Valkey Keyspace & TTLs

| Key Pattern | Purpose | TTL |
|---|---|---|
| `apikey:{sha256}` | Cached auth context (`AuthenticatedKey` JSON); invalidated on `PATCH /api/teams/{id}`, `DELETE /api/teams/{id}`, and `DELETE /api/keys/{id}` | `60 s` |
| `rpm:{api_key_id}:{YYYYMMDDHHMM}` | Atomic fixed-window RPM counter (`INCR` + `EXPIRE`) | `90 s` |
| `budget:inr:{team_id}` / `budget:tokens:{team_id}` | Cached spend & token totals hydrated via `SET NX` from `traces` | `86400 s` |
| `cb:{provider}:state` / `cb:{provider}:failures` | 3-state circuit breaker (`closed` / `open` / `half_open`) | `3600 s` |
| `cb:{provider}:open_until` | Epoch cooldown deadline | `cooldown + 60 s` |
| `cb:{provider}:half_open_inflight` | Concurrent probe guard during `half_open` | `30 s` |
| `cache:hits:{scope}` / `cache:misses:{scope}` | Global & per-team semantic cache hit-rate counters | persistent |
| `prompt:active:{name}` | Live promoted prompt version; refreshed on `POST /api/prompts/{id}/promote` | `300 s` |
| `tomato:traces` | Valkey Stream (`MAXLEN ~ 10000`, consumer group `tomato_workers`) | capped stream |

---

## 3. Key Engineering Trade-offs

1. **FastAPI + `RUN_IN_PROCESS_WORKER` switch on Render Free:**
   - One Python 3.12-slim container spawns the exact same `services.worker.main.run_worker()` coroutine inside FastAPI `lifespan` when `RUN_IN_PROCESS_WORKER=true` (fitting Render Free's single web service under `512 MB` RAM).
   - Setting `RUN_IN_PROCESS_WORKER=false` runs `services/worker` as a dedicated container (demonstrated in `docker-compose.yml`).
2. **Unified Vercel App Router streaming proxy over `next.config.mjs` `rewrites()`:**
   - One live submission URL serves both the Next.js UI and all gateway/eval routes (`/v1/*`, `/api/*`, `/health`) with zero browser CORS.
   - Dedicated Node.js route handlers (`apps/admin-ui/lib/proxy.ts`, `maxDuration = 60`, `dynamic = "force-dynamic"`) pipe `upstream.body` unbuffered, send `accept-encoding: identity` to prevent decompression/length mismatches, strip hop-by-hop headers (`Connection`, `Transfer-Encoding`), and preserve exact `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `X-Tomato-*`, and `Retry-After` headers.
   - Keeps Render Free, Neon Free (`SELECT 1`), and Aiven Valkey Free (`PING`) awake through **31 Jan** with a single `cron-job.org` 10-minute `GET /health` ping.
3. **Neon PostgreSQL over Supabase Free:**
   - Supabase Free pauses projects after 7 days of inactivity, risking downtime during the post-submission window. Neon Free supports fast serverless wakeup and native `pgvector` HNSW indexes.
4. **Aiven Valkey Free over Upstash Redis Free:**
   - Long-polling Valkey Streams (`XREADGROUP ... BLOCK 5000`) continuously consumes Upstash's monthly command cap even when idle. Aiven Valkey Free provides dedicated TLS (`rediss://`) without per-command billing traps.
5. **Native Gemini `gemini-embedding-001` (768 dims) over local embeddings:**
   - Render Free caps RAM at `512 MB`. Running local sentence-transformers risks OOM crashes; calling Gemini's embedding API via the shared `httpx.AsyncClient` pool keeps RAM tiny with a strict `4s` fail-open timeout.
6. **Single shared `httpx.AsyncClient` (`max_connections=100, max_keepalive_connections=20`):**
   - Eliminates per-request TLS handshakes to Groq and Gemini, keeping gateway handshake overhead at **1–2 ms** under 50 concurrent streams.

---

## 4. Deep-Dive Answers to the 4 Walkthrough Questions

### Q1. Where does the hot path end?
Inside `services/gateway/routes/chat.py` right after the response is handed off to the client:
1. Auth (`get_authenticated_key` — Valkey cache hit)
2. Atomic RPM & budget checks (`services/gateway/limits.py`)
3. Blocked-topic policy check & PII redaction (`services/gateway/guardrails.py`)
4. Optional semantic cache lookup (bypassed for streams, tools, high temp, chaos)
5. Candidate routing (`cheapest`: `gemini-3.5-flash-lite` → `openai/gpt-oss-20b`; `fastest`: `openai/gpt-oss-20b` → `gemini-3.5-flash-lite`; `best_quality`: `openai/gpt-oss-120b` → `gemini-3.5-flash-lite`), chaos check, circuit breaker check, retry/failover, and SSE forwarding (or non-stream response + max 1 JSON-schema repair retry)
6. **Exit boundary:** `enqueue_trace_event(...)` spawns a tracked **fire-and-forget `asyncio.create_task`** calling `XADD tomato:traces MAXLEN ~ 10000` with a strict `1.0 s` timeout (dropping & logging on queue saturation rather than failing user traffic).

**Off the hot path:** Postgres `traces` inserts (`services/worker/main.py`), `semantic_cache` writes, G3 shadow calls, eval runner jobs, and dashboard aggregations.

### Q2. How does the circuit breaker open and close?
Implemented in `services/gateway/circuit_breaker.py` backed by Valkey:
- **`closed` → `open`:** On real retryable upstream failures (`429`, `5xx`, timeouts, network errors), `cb:{provider}:failures` increments. Once `>= CB_FAILURE_THRESHOLD` (default `3`), state switches to `open` and `open_until` is set to `now + CB_COOLDOWN_SECONDS` (default `30 s`). Non-retryable `4xx` errors do **not** trip the breaker.
- **`open` → `half_open`:** Once `now >= open_until`, the next request transitions state to `half_open` and increments `cb:{provider}:half_open_inflight` so only `CB_HALF_OPEN_MAX_CALLS` (default `1`) probe passes through — preventing a thundering herd.
- **`half_open` → `closed` / `open`:** Probe success resets `state=closed`, `failures=0`, and clears `open_until`. Probe failure immediately re-opens for another cooldown window.
- **Chaos isolation:** `X-Tomato-Chaos: fail-provider=<name>` synthesizes a retryable `503` **before** touching `CircuitBreaker` — synthetic test failures never poison global provider health.
- **Valkey resilience:** If Valkey is temporarily unreachable, `allow_request()` fails open so user traffic isn't dropped.

### Q3. How do you stop the semantic cache from serving a wrong answer?
Layered defense in `services/gateway/semantic_cache.py`:
1. **Strict tenant & prompt isolation:** Every `pgvector` cosine query filters by `team_id = $2::uuid AND system_prompt_hash = $3 AND expires_at > NOW()`. One team's response or system prompt instruction can never leak to another.
2. **High similarity threshold & TTL:** Cosine similarity must be `>= 0.94` (`SEMANTIC_CACHE_THRESHOLD`), and entries expire via `SEMANTIC_CACHE_TTL_SECONDS` (`3600 s`).
3. **Mandatory bypass matrix** (both reads and writes skipped):
   - `tools` provided in request
   - Multi-turn history containing `role="tool"` or `tool_calls`
   - `temperature > 0.2` (creative/non-deterministic outputs)
   - `stream: true`
   - `response_format` specified (prevents cached plain text breaking `json_schema`)
   - `X-Tomato-Chaos` header present (never masks chaos fallback tests)
   - `X-Tomato-Cache: bypass` header or `SEMANTIC_CACHE_ENABLED=false`
4. **PII hygiene:** Cache embeddings & stored prompts use already-PII-redacted text.

### Q4. What breaks first at 10× traffic?
In order of likelihood under the current free-tier deployment:
1. **Render Free CPU (`0.1 vCPU`) & single worker event loop:** Regex PII scanning, JSON parsing, and 500 concurrent SSE connections saturate a single Python process. *Fix:* Run multiple `uvicorn` workers behind a load balancer on paid compute with horizontal autoscaling.
2. **Upstream LLM free-tier RPM/TPM quotas:** Groq and Gemini free tiers throttle well before FastAPI saturates. *Fix:* Paid provider tiers, weighted load-balancing across multiple keys/regions, and additional providers (e.g., OpenRouter / Bedrock / Vertex).
3. **Embedding call latency on semantic cache misses:** Every cacheable miss makes a synchronous `POST :embedContent` call (~300–1200 ms) before calling the LLM. *Fix:* Run a co-located quantized embedding service (ONNX / TEI) or exact-hash L1 cache in Valkey in front of `pgvector`.
4. **Neon `asyncpg` connection pool (`max_size=10`) & `traces` write volume:** High QPS exhausts connections during cache lookups and observability queries. *Fix:* Neon PgBouncer pooling, separate `worker` process (`RUN_IN_PROCESS_WORKER=false`), partition `traces` by day, or migrate hot traces to ClickHouse.
5. **Single-instance Valkey memory/CPU:** High RPM & stream volume fills `tomato:traces` if the worker lags. *Fix:* Redis Cluster / managed multi-node Valkey + sharded consumer groups + Prometheus lag alerts.
