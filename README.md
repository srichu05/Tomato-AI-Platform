# Tomato AI Platform — Internal LLM Gateway & Control Plane

Tomato's unified, OpenAI-compatible AI platform built on a **100% free-tier stack**: routing, fallbacks, circuit breakers, budgets, semantic caching, PII guardrails (including Hindi/Devanagari), prompt versioning & evals, async tracing, shadow traffic, a real refund-resolution agent, an MCP server, and a Next.js engineering console.

> **Live Demo Links** *(populate after Render & Vercel deploy)*
> - **Admin UI (Vercel Free):** `<YOUR_VERCEL_URL>`
> - **Gateway API (Render Free):** `<YOUR_RENDER_URL>`
> - **Health Check:** `<YOUR_RENDER_URL>/health`

---

## Feature Status

| Requirement | Status | Implementation / Endpoints |
|---|---|---|
| **M1** OpenAI-compatible Gateway (SSE + `tools`, ≥2 providers) | Done | `POST /v1/chat/completions` (`groq`: `openai/gpt-oss-20b`, `openai/gpt-oss-120b`; `gemini`: `gemini-3.5-flash-lite`) |
| **M2** Routing, retries, circuit breaker & `X-Tomato-Chaos` | Done | `cheapest` / `fastest` / `best_quality` for `"model": "auto"`, Valkey 3-state CB (`GET /api/circuit-breakers`), chaos header isolated per request |
| **M3** Per-key RPM & per-team token/₹ budgets | Done | Atomic Valkey fixed-window RPM (`429` + `Retry-After`), INR & token budget enforcement, SSE `include_usage` accounting |
| **M4** Semantic cache (team-isolated `pgvector`) | Done | Gemini `gemini-embedding-001` (768 dims), HNSW cosine index, `team_id` + `system_prompt_hash` + TTL isolation, `GET /api/cache/stats` |
| **M5** Guardrails (PII, blocked topics, JSON schema repair) | Done | Phone, email, Verhoeff-validated Aadhaar, PAN redaction before providers & logs; blocked topics (`400`); `json_schema` validation w/ 1 repair retry (`422` on double failure) |
| **M6** Prompt registry & eval runner | Done | Versioned `{{variable}}` prompts, zero-deploy `POST /api/prompts/{id}/promote` (Valkey refresh), `POST /api/evals/run` (`202`), v1 vs v2 matrix across Groq & Gemini |
| **M7** Async trace pipeline & observability | Done | Fire-and-forget Valkey `XADD` → batched `XREADGROUP` worker → Neon `traces`; `GET /api/metrics/overview`, `/api/metrics/teams`, `/api/traces` |
| **M8** Refund-resolution reference agent | Done | `apps/refund_agent/agent.py` (3 Neon `mock_orders` tools strictly via `POST /v1/chat/completions`), `GET /api/orders`, `POST /api/agent/refund` |
| **G1** Admin UI (`apps/admin-ui/`) | Done | Next.js 15 App Router console (5 tabs: Overview, Teams, Prompts & Evals, Refund Agent, Shadow & Playground) |
| **G2** Load test (50 concurrent SSE streams) | Done | `tests/load_test.py` — **p95 gateway overhead `2.00 ms`** (`< 50 ms` target) |
| **G3** Shadow traffic & comparison report | Done | `X-Tomato-Shadow-Model: <provider>:<model>` + env sampling, `GET /api/shadow/report` |
| **Bonus** MCP server | Done | `services/mcp_server/server.py` (4 read-only stdio tools: spend leaderboard, error rates, CB states, recent traces) |
| **Bonus** Hindi PII detection | Done | Devanagari numeral normalization (`०-९` → `0-9`) + Hindi phone/Aadhaar/PAN cues (standalone cues without values preserved) |

### Automated Evaluation Contract Endpoints
- `POST /v1/chat/completions` — `Authorization: Bearer <api_key>`, `stream: true` (`Cache-Control: no-cache`, `X-Accel-Buffering: no`), full `tools` / `tool_calls`
- `X-Tomato-Chaos: fail-provider=<name>` — forces single-request failure without poisoning global circuit breaker state
- `POST /api/eval/team` *(when `ENABLE_EVAL_HOOKS=true`)* — accepts optional `{"rpm", "budget_inr", "blocked_topics"}`, returns `{"api_key": "tm_..."}`
- `GET /api/eval/providers` *(when `ENABLE_EVAL_HOOKS=true`)* — returns `{"providers": ["groq", "gemini"]}`

---

## G2 Load Test Results (50 Concurrent SSE Streams)

Reproduce locally:
```bash
python tests/load_test.py --mode local-benchmark --concurrency 50 --requests 50
```
Measured against the real FastAPI gateway hot path (Auth + Valkey RPM/Budget + Blocked Topics + PII Redaction + Routing + Circuit Breaker + SSE Framing + Async `XADD`) with a controlled upstream SSE stub (5 chunks + usage + `[DONE]`):

| Metric | Value |
|---|---|
| Mode | `local-benchmark` |
| Concurrency | 50 |
| Requests | 50 |
| Success Rate | 100.0% (50/50, 0 errors) |
| p50 Gateway Overhead (`X-Tomato-Latency-Ms`) | **1.00 ms** |
| p95 Gateway Overhead (`X-Tomato-Latency-Ms`) | **2.00 ms** (`PASS < 50 ms`) |
| p99 Gateway Overhead (`X-Tomato-Latency-Ms`) | **4.51 ms** |
| Throughput | **89.9 req/s** (wall: `0.556 s`) |

*Note:* The in-process `httpx.ASGITransport` client drain time (`332.31 ms` p50 / `473.25 ms` p95) includes single-process client buffering overhead on Windows Python 3.10; even a bare FastAPI `StreamingResponse` (zero gateway logic) measured `1513 ms` p50 / `2801 ms` p95 over Windows `uvicorn` loopback, confirming the gateway itself adds only **1–2 ms** overhead per stream.

To benchmark against a deployed URL:
```bash
python tests/load_test.py --mode live --base-url https://<your-render-service>.onrender.com --concurrency 50 --requests 50
```

---

## Tech Stack (100% Free Tier)
- **Gateway & Control Plane:** Python FastAPI (`uvicorn`, `httpx.AsyncClient`, `asyncpg`, `redis.asyncio`) on **Render Free** (`render.yaml`)
- **Database & Vector Store:** **Neon PostgreSQL + `pgvector`** (HNSW cosine index, 768 dims)
- **Cache, Limits, Circuit Breaker & Queue:** **Aiven Valkey Free** (`rediss://` TLS)
- **LLM Providers & Embeddings:** **Groq** (`openai/gpt-oss-20b`, `openai/gpt-oss-120b`) & **Google Gemini** (`gemini-3.5-flash-lite`, `gemini-embedding-001`)
- **Admin UI:** **Next.js 15** (App Router, TypeScript, Tailwind CSS, Recharts) on **Vercel Free** (`apps/admin-ui/`)

---

## Local Setup

### Option A — Python + Next.js (Neon + Aiven Valkey in `.env`)
```bash
# 1. Backend environment
cp .env.example .env   # Fill in DATABASE_URL, REDIS_URL, GROQ_API_KEY, GEMINI_API_KEY
python -m venv .venv
.venv\Scripts\activate  # Windows (or source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt

# 2. Initialize schema & idempotent demo data
python -m db.init_db
python -m db.seed_demo

# 3. Start gateway (terminal 1) and worker (terminal 2, when RUN_IN_PROCESS_WORKER=false)
uvicorn services.gateway.main:app --reload --port 8000
python -m services.worker.main

# 4. Start Next.js Admin UI (terminal 3)
cd apps/admin-ui
cp .env.example .env.local
npm install
npm run dev
```

### Option B — Multi-Service Docker Compose
```bash
docker compose up --build
```
Starts `pgvector/pgvector:pg16`, `redis:7-alpine`, `gateway` (`RUN_IN_PROCESS_WORKER=false`), and `worker`.

### Testing & Live Verification
```bash
# Unit & contract suite (32 tests)
pytest -v

# Verify all 8 mandatory grading requirements on a deployed URL
python tests/verify_live.py --base-url https://<your-render-service>.onrender.com

# Run Bonus MCP server over stdio
python -m services.mcp_server.server
```

---

## Test Access & Security Hygiene
- **Read-only dashboard views** (Overview, Traces, Prompts, Evals, Refund Agent Sandbox, Shadow Report) work immediately in an **incognito window** with no login required.
- **Mutating Control Plane routes** (`POST /api/teams`, `PATCH /api/teams/{id}`, `POST /api/teams/{id}/keys`, `DELETE /api/keys/{id}`) require the `X-Admin-Key` header matching `ADMIN_API_KEY` (enterable in the top-right UI modal, stored in `sessionStorage` only).
- **Automated evals / Gateway Playground** mint isolated `tm_...` API keys via `POST /api/eval/team` (only SHA-256 hashes are persisted in Postgres).
- **Secrets hygiene:** `.env`, `.venv/`, `node_modules/`, and `.next/` are gitignored; `render.yaml` uses `sync: false` for all secrets.

---

## AI Usage Log
Built solo with **Google Antigravity (Gemini)** assisting with planning, scaffolding, test authoring, and debugging under human architectural direction and review:
- **Planning & Governance:** Analyzed `Tomato-AI PS.pdf`, designed the 6-step free-tier architecture (Neon `pgvector` + Aiven Valkey + Render Free + Vercel Free), and codified immutable contracts and hot-path invariants in `AGENTS.md`.
- **Implementation:** Scaffolded `packages/shared/`, `services/gateway/`, `services/worker/`, `services/mcp_server/`, `apps/refund_agent/`, `apps/admin-ui/`, `db/schema.sql`, `db/seed_demo.py`, `Dockerfile`, `docker-compose.yml`, and `render.yaml`.
- **Live Debugging & Fixes:**
  - Discovered deprecated Groq/Gemini default model IDs during live smoke tests and migrated to active `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, and `gemini-3.5-flash-lite`.
  - Fixed Gemini OpenAI-compat list-wrapped error JSON parsing (`[{"error": ...}]`).
  - Added CORS `expose_headers` so browser `fetch()` in the Playground reads `X-Tomato-*` headers, plus `GET /api/teams/{team_id}/keys` for key revocation.
  - Caught Groq tool-less eval `400` (`Tool choice is none, but model called a tool`) and added plain-text eval guidance so the 20-call v1 vs v2 matrix scored `20/20` `200 OK`.
  - Mathematically corrected the Verhoeff Aadhaar check digit in `tests/verify_live.py` (`2345 6789 0124`) and benchmarked bare FastAPI vs gateway overhead on Windows loopback.
- **Verification:** All 32 pytest tests, Next.js production build, live Neon/Valkey/Groq/Gemini smoke tests, and the 50-stream G2 benchmark were executed and verified directly.
