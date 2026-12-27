# Tomato AI Platform — Admin UI (`apps/admin-ui`)

Swiss Editorial light-mode Next.js 15 (App Router, TypeScript, Tailwind CSS, Recharts) engineering console for the Tomato AI Platform, deployed on **Vercel Free** (`https://tomato-ai-platform-ivory.vercel.app`) with an unbuffered same-origin streaming proxy for `/v1/*`, `/api/*`, and `/health`.

## Views
1. **01 Overview** — Hero KPI ledger (`Requests`, `p50 / p95 ms`, `Total Spend ₹`, `Cache Hit %`), architectural pipeline schematic, latency profile chart, teams & spend ledger, and expandable traces ledger.
2. **02 Teams & Keys** — Team CRUD, routing policies, INR/token budgets, blocked topics, one-time API key minting & revocation.
3. **03 Prompts & Evals** — Versioned prompts, `{{variables}}` tags, 1-click zero-deploy promotion, v1 vs v2 model comparison runner.
4. **04 Refund Agent** — Interactive sandbox executing real tool calls through `/v1/chat/completions` beside live `mock_orders`.
5. **05 Playground & Shadow** — Shadow comparison ledger + live Gateway Tester exposing `X-Tomato-*` headers, chaos injection & PII redaction.

## Local Development
```bash
cd apps/admin-ui
cp .env.example .env.local
npm install
npm run dev
```
Open `http://localhost:3000`.

## Vercel Free Deployment
- **Root Directory:** `apps/admin-ui`
- **Server-Side Env Var:** `GATEWAY_ORIGIN=https://tomato-ai-gateway-5yym.onrender.com`
- **`NEXT_PUBLIC_API_BASE_URL`:** Leave unset so the browser uses the same-origin streaming proxy (`app/v1/[...path]/route.ts`, `app/api/[...path]/route.ts`, `app/health/route.ts`).
