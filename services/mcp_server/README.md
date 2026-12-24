# Tomato AI Platform — MCP Server (`services/mcp_server`)

Read-only Model Context Protocol server exposing live platform observability and spend tools over **stdio**.

## Exposed Tools
1. `get_top_spending_team(hours: int = 24)` — Spend leaderboard from Neon `traces` ("which team spent the most yesterday?").
2. `get_provider_error_rates(hours: int = 24)` — Error rate, fallback count, and p50/p95 latency per provider.
3. `get_circuit_breaker_status()` — Live Valkey circuit breaker state per active provider.
4. `list_recent_traces(limit: int = 10, team_id: str | None = None)` — Sanitized recent traces (no raw prompts or PII).

## Run Locally (stdio)
```bash
python -m services.mcp_server.server
```

## Example MCP Client Config (Cursor / Claude Desktop)
```json
{
  "mcpServers": {
    "tomato-ai-platform": {
      "command": "python",
      "args": ["-m", "services.mcp_server.server"],
      "cwd": "/path/to/Tomato-AI"
    }
  }
}
```
Ensure `DATABASE_URL` and `REDIS_URL` are present in `.env` or passed via client `env`.
