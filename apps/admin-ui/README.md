# Tomato AI Platform — Admin UI (`apps/admin-ui`)

Next.js (App Router, TypeScript, Tailwind CSS) engineering console for the Tomato AI Platform, deployed on **Vercel Free**.

## Views
1. **Overview & Traces** — KPIs, `1h`/`24h`/`7d` windows, team latency chart & budget progress bars, filterable recent traces.
2. **Teams & Policies** — Team CRUD, routing policies, INR/token budgets, blocked topics, one-time API key minting & revocation.
3. **Prompts & Evals** — Versioned prompts, `{{variables}}` pills, 1-click zero-deploy promotion, v1 vs v2 model comparison runner.
4. **Refund Agent** — Interactive chat sandbox executing real tool calls through `/v1/chat/completions` beside live `mock_orders`.
5. **Shadow & Playground** — Shadow comparison report + live Gateway Tester exposing `X-Tomato-*` headers, chaos injection & PII redaction.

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
- **Environment Variable:** `NEXT_PUBLIC_API_BASE_URL=https://<your-render-service>.onrender.com`
