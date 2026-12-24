# MCP Tools Catalog (`src/mcp_server/`)

The standalone **`FastMCP`** server exposes **5 read-only operational tools** over both **`stdio`** (local Claude / Antigravity / test clients) and **Streamable HTTP** (Cloud Run).

## Security & Guardrails
- **Read-only by design:** No mutating, write, or shell-exec tools are registered.
- **Strict Pydantic v2 schemas:** Every input field enforces bounds (e.g., `window_minutes` 1–10080, `limit` 1–100, token counts ≥ 0).
- **Gateway allowlist:** `MCPToolClient` rejects any tool not listed in `MCP_ALLOWED_TOOLS` with `ToolPolicyError` (`403`).
- **Timeout enforcement:** Per-tool `asyncio.wait_for` cap (`MCP_TOOL_TIMEOUT_S`, default `5.0s`).
- **Private Cloud Run auth:** Deployed with `--no-allow-unauthenticated`; `gateway-api` attaches OIDC ID tokens when `USE_VERTEX_ADC=true`.

## Tool Reference

| Tool | Inputs | Output | Purpose |
| :--- | :--- | :--- | :--- |
| `get_model_health` | *(none)* | `ModelHealthResult` | Primary & fallback backend status, endpoint, and credential configuration |
| `query_inference_metrics` | `window_minutes: int = 60`, `backend: str \| None = None` | `QueryMetricsResult` | Aggregated request count, errors, fallbacks, avg TTFT, p95 latency, cost, savings (`DuckDB` or `BigQuery`) |
| `estimate_request_cost` | `model: str`, `prompt_tokens: int`, `completion_tokens: int` | `EstimateCostResult` | Itemized USD cost and savings vs baseline fallback model |
| `search_recent_errors` | `limit: int = 10`, `error_code: str \| None = None` | `SearchErrorsResult` | Most recent failed requests from the inference ledger |
| `list_routing_rules` | *(none)* | `RoutingRulesResult` | Active primary/fallback models, token & SLA thresholds, budgets, and tool allowlist |

## Client Configuration Examples

### Local `stdio` (Claude Desktop / Antigravity)
```json
{
  "mcpServers": {
    "infer-mcp-gateway": {
      "command": "uv",
      "args": ["run", "--no-sync", "python", "-m", "mcp_server.server", "--transport", "stdio"],
      "cwd": "C:/Users/nikhil/Projects/Enterprise Adaptive Inference & MCP Tool Gateway"
    }
  }
}
```

### Remote Streamable HTTP (Cloud Run)
```powershell
# Start locally
uv run --no-sync python -m mcp_server.server --transport streamable-http --host 0.0.0.0 --port 8002
```
Endpoint: `http://localhost:8002/mcp` (or `https://<mcp-server-cloud-run-url>/mcp` with an IAM OIDC bearer token).
