# AGENTS.md — Tomato AI Platform

Authoritative project rules for all coding sessions in this repository. Never violate the immutable grading contract or hot-path/security invariants below.

## 1. Locked-In Stack
- **Backend / Gateway:** Python FastAPI served by `uvicorn` on **Render Free**.
  - HTTP client: `httpx.AsyncClient` (one shared pooled client in FastAPI lifespan, never per-request sync clients).
  - Database driver: `asyncpg` (raw `postgresql://...` with `sslmode=require`, never `postgresql+asyncpg://`).
  - Queue / Cache / Limits: `redis.asyncio` against **Aiven Valkey Free** (`REDIS_URL`, TLS `rediss://`).
- **Database & Vectors:** **Neon PostgreSQL + `pgvector`** (`DATABASE_URL`).
- **Frontend:** **Next.js** in `apps/admin-ui/` deployed on **Vercel Free** (`NEXT_PUBLIC_API_BASE_URL`).
- **Active LLM Providers:** `groq` and `gemini` only (`ENABLE_OPENROUTER=false` by default so unconfigured providers never appear in `GET /api/eval/providers`).
- **Embeddings:** Google Gemini `gemini-embedding-001` with `GEMINI_EMBEDDING_DIMENSIONS=768` for semantic cache vectors.
- **Python compatibility:** Local dev may run Python 3.10 while Docker uses Python 3.12-slim; avoid 3.11/3.12-only syntax (`StrEnum`, `asyncio.TaskGroup`, `type X = ...`).

## 2. Deployment & Worker Mode Switch
- `RUN_IN_PROCESS_WORKER=true` (**Render Free**): spawns the Valkey Streams trace consumer inside FastAPI's `lifespan` context manager.
- `RUN_IN_PROCESS_WORKER=false` (local / multi-service): runs `services/worker` as a separate process consuming `TRACE_STREAM_NAME` (`tomato:traces`).
- Both modes must invoke the exact same worker consumer coroutine from `services/worker/main.py`.

## 3. Immutable Grading Contract (NEVER rename or break)
1. **`POST /v1/chat/completions`**
   - OpenAI-compatible request/response format.
   - Auth via `Authorization: Bearer <api_key>`.
   - SSE streaming (`stream: true`) must emit `Content-Type: text/event-stream`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no`.
   - Full `tools` / `tool_choice` / `tool_calls` support for both streaming and non-streaming responses.
2. **Dynamic Policy Routing**
   - Unknown model names (including `"model": "auto"`) must route using the team's policy (`cheapest`, `fastest`, `best_quality`).
3. **Chaos Injection Header**
   - Header `X-Tomato-Chaos: fail-provider=<name>` must force `<name>` to fail **for that single request only** without poisoning global circuit breaker state, and fall back cleanly to another healthy provider.
4. **Automated Evaluation Hooks** (mounted **only** when `ENABLE_EVAL_HOOKS=true`)
   - `POST /api/eval/team` — accepts optional `{"rpm", "budget_inr", "blocked_topics"}`, creates a team + key, returns `{"api_key": "tm_..."}`.
   - `GET /api/eval/providers` — returns `{"providers": ["groq", "gemini"]}` (exact names accepted by `X-Tomato-Chaos`, never exposing disabled/unconfigured providers).

## 4. Hot-Path & Reliability Invariants
- **Strictly async I/O only:** Never use blocking I/O (`requests`, sync `psycopg2`, sync `redis`, blocking file I/O, or `time.sleep`) in gateway request handlers or middleware.
- **No Postgres writes on the hot path:** Never `await` Postgres trace or spend-ledger writes inside `POST /v1/chat/completions`. Enqueue trace events to Valkey Streams via non-blocking/fire-and-forget `XADD` with a tight timeout; log and drop on queue saturation rather than failing user traffic.
- **Circuit breaker isolation:** Per-request chaos failures (`X-Tomato-Chaos`) bypass circuit breaker failure counters and cooldown transitions.
- **Health check:** `GET /health` must execute `await redis.ping()` and lightweight `SELECT 1` on Postgres, returning `200` when healthy and `503` when degraded.
- **Semantic cache isolation & safety:**
  - Isolate entries by `team_id` + `system_prompt_hash` + TTL (`SEMANTIC_CACHE_TTL_SECONDS`).
  - Bypass cache when `tools` are provided **or** `temperature > 0.2`.
- **Budget & rate-limit accuracy:** Per-key RPM returns HTTP `429` with clear error JSON; usage accounting must match provider-reported token counts (including streamed usage chunks).

## 5. Security & Secrets Invariants
- **PII redaction before providers & logs:** Redact phone numbers, email addresses, Aadhaar, PAN, and Hindi PII patterns (Devanagari digits and Hindi field cues) *before* sending prompts to upstream LLM providers and *before* emitting logs or trace payloads.
- **JSON-schema guardrails:** When `response_format.type == "json_schema"` is requested, validate output and perform at most **one** automatic repair retry.
- **Secrets hygiene:** Never commit `.env` or any real API keys/credentials, never print or log secret values (even in debug scripts or diffs), and keep `.env.example` synchronized whenever env vars change.
- **API keys:** Store only SHA-256 hashed API keys in Postgres; return raw keys only at creation time.

## 6. Repository Boundaries
Keep code cleanly separated across these directories:
- `packages/shared/` — Config/env loading, Pydantic schemas, pricing tables, logging helpers, Valkey/DB client factories.
- `services/gateway/` — FastAPI data plane + control-plane API, provider adapters (`groq`, `gemini`), router, circuit breaker, guardrails, semantic cache, eval hooks.
- `services/worker/` — Valkey Streams consumer (`XREADGROUP` batched) writing traces & usage ledger to Postgres, plus background eval runner jobs.
- `services/mcp_server/` — MCP server exposing platform observability/budget tools.
- `apps/refund_agent/` — Tomato refund-resolution reference agent (must talk to LLMs **only** through `POST /v1/chat/completions`).
- `apps/admin-ui/` — Next.js admin dashboard & observability UI (Vercel Free).
- `db/` — SQL migrations, `pgvector` schema setup, and seed data (mock orders, eval datasets, demo prompts).
- `tests/` — Unit, integration, contract (chaos header, eval hooks, SSE, tool calls, PII, cache isolation), and load tests.

## 7. Engineering & Verification Expectations
- Keep changes minimal, typed, and well-tested; never touch unrelated files.
- Before declaring a phase done, run targeted `pytest` tests and confirm the grading contract endpoints match this document verbatim.
- Record notable AI-assisted implementation steps in `README.md`'s AI usage log and keep `ARCHITECTURE.md` aligned with real code.
