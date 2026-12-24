-- Tomato AI Platform — Neon PostgreSQL + pgvector Schema
-- Strictly idempotent: safe to run repeatedly via `python -m db.init_db`.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Teams
CREATE TABLE IF NOT EXISTS teams (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    routing_policy TEXT NOT NULL DEFAULT 'cheapest',
    budget_inr NUMERIC(12, 4) NOT NULL DEFAULT 100.0,
    token_budget BIGINT NOT NULL DEFAULT 1000000,
    blocked_topics JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 2. API Keys (SHA-256 hashed only; raw key returned once on creation)
CREATE TABLE IF NOT EXISTS api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    key_hash TEXT UNIQUE NOT NULL,
    key_prefix TEXT NOT NULL,
    rpm_limit INT NOT NULL DEFAULT 60,
    is_active BOOL NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_api_keys_team_id ON api_keys(team_id);

-- 3. Prompt Registry
CREATE TABLE IF NOT EXISTS prompts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT UNIQUE NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    active_version_id UUID NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 4. Prompt Versions
CREATE TABLE IF NOT EXISTS prompt_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    prompt_id UUID NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    version INT NOT NULL,
    template TEXT NOT NULL,
    variables JSONB NOT NULL DEFAULT '[]'::jsonb,
    model TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (prompt_id, version)
);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_prompt_id ON prompt_versions(prompt_id);

-- 5. Eval Datasets
CREATE TABLE IF NOT EXISTS eval_datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    items JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 6. Eval Runs
CREATE TABLE IF NOT EXISTS eval_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    prompt_id UUID REFERENCES prompts(id) ON DELETE SET NULL,
    dataset_id UUID REFERENCES eval_datasets(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    results JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_eval_runs_created_at ON eval_runs(created_at DESC);

-- 7. Semantic Cache (team + system_prompt_hash + TTL isolated; 768-dim gemini-embedding-001)
CREATE TABLE IF NOT EXISTS semantic_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    system_prompt_hash TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    embedding vector(768) NOT NULL,
    response_json JSONB NOT NULL,
    model_used TEXT,
    provider_used TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_semantic_cache_lookup
    ON semantic_cache(team_id, system_prompt_hash, expires_at);
CREATE INDEX IF NOT EXISTS idx_semantic_cache_embedding_hnsw
    ON semantic_cache USING hnsw (embedding vector_cosine_ops);

-- 8. Traces (populated asynchronously off the hot path via Valkey Streams worker)
CREATE TABLE IF NOT EXISTS traces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    team_id UUID REFERENCES teams(id) ON DELETE SET NULL,
    api_key_id UUID,
    route TEXT,
    model_requested TEXT,
    model_used TEXT,
    provider TEXT,
    prompt_tokens INT NOT NULL DEFAULT 0,
    completion_tokens INT NOT NULL DEFAULT 0,
    total_tokens INT NOT NULL DEFAULT 0,
    cost_inr NUMERIC(12, 6) NOT NULL DEFAULT 0,
    latency_ms INT NOT NULL DEFAULT 0,
    ttft_ms INT NULL,
    status_code INT,
    error_type TEXT NULL,
    cache_hit BOOL NOT NULL DEFAULT false,
    fallback_used BOOL NOT NULL DEFAULT false,
    pii_redacted BOOL NOT NULL DEFAULT false,
    is_shadow BOOL NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_traces_team_created_at
    ON traces(team_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_created_at
    ON traces(created_at DESC);

-- 9. Mock Orders (for Tomato refund-resolution reference agent)
CREATE TABLE IF NOT EXISTS mock_orders (
    order_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    status TEXT NOT NULL,
    total_inr NUMERIC(10, 2) NOT NULL,
    delivered_at TIMESTAMPTZ NULL,
    items JSONB NOT NULL DEFAULT '[]'::jsonb,
    refund_status TEXT NOT NULL DEFAULT 'none'
);
