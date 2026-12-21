# Handoff

## Completed
- **Slice 1 — Scaffold & Config:**
  - Initialized git repo on `main`.
  - Created Clean Architecture package layout (`src/gateway/{transport,domain,infra}`, `src/mcp_server/tools`, `tests/unit`).
  - Added `pyproject.toml` with runtime/dev/gcp/ui dependency split and strict `ruff`, `mypy`, `pytest` config.
  - Added 12-Factor `Settings` (`src/gateway/config.py`) with `prod` fail-fast validation.
  - Added `structlog` JSON logging setup (`src/gateway/infra/logging.py`).
  - Added unit tests (`tests/unit/test_config.py`), `.env.example`, `.gitignore`, `AGENTS.md`, and `.github/workflows/ci.yml`.
- **Slice 2 — Domain Layer + Unit Tests:**
  - Added pure domain modules (`exceptions.py`, `models.py`, `ports.py`, `circuit_breaker.py`, `router.py`, `cost.py`, `tool_policy.py`) with zero cloud/HTTP/framework imports.
  - Added unit tests for every module plus an AST boundary test verifying domain import isolation (29 passed, 100% branch coverage).
- **Slice 3 — MCP Server (`FastMCP`) + Contract Tests:**
  - Added strict Pydantic schemas (`src/mcp_server/schemas.py`).
  - Added 5 read-only operational tools (`src/mcp_server/tools/ops_tools.py`) with `MetricsReader` protocol and async `DuckDBMetricsReader` (`asyncio.to_thread`, `CAST(timestamp AS VARCHAR)` to avoid `pytz` dependency).
  - Added `FastMCP` server factory & CLI entrypoint supporting `stdio` and `streamable-http` (`src/mcp_server/server.py`).
  - Added contract tests (`tests/contract/test_mcp_server.py`): discovery, schemas, happy paths, empty/seeded DuckDB, invalid args, and timeout enforcement (35 passed, 97.94% coverage).
- **Slice 4 — Gateway API, Clients & `mock_vllm`:**
  - Added OpenAI-compatible async clients (`src/gateway/infra/vllm_client.py`, `src/gateway/infra/fallback_client.py`) with TTFT timing, bounded `tenacity` retries, and stream cleanup.
  - Added policy-gated Streamable HTTP `MCPToolClient` (`src/gateway/infra/mcp_client.py`) and bounded `InMemoryMetricsSink` (`src/gateway/infra/metrics_sink.py`).
  - Added transport layer (`auth.py` constant-time bearer auth, `middleware.py` `X-Request-ID` + structured logs + exception mapping, `routes.py` `/healthz`, `/readyz`, `/v1/route/explain`, `/v1/chat/completions` JSON/SSE, `/v1/metrics/summary`) and app factory (`src/gateway/app.py`).
  - Added GPU-free `inference/mock_vllm/app.py` with chaos toggle (`/admin/chaos`) and SSE streaming.
  - Added integration tests (`tests/integration/test_gateway_api.py`): 44 passed, 91.26% total coverage.
- **Slices 5–7 — Observability, GCP Deployment Configs, Benchmarks & UI:**
  - Added `OpenTelemetry` + optional `Langfuse` helpers (`src/gateway/infra/telemetry.py`).
  - Added `JSONLMetricsSink`, `DuckDBMetricsSink`, `BigQueryMetricsSink`, and `build_metrics_sink` (`src/gateway/infra/metrics_sink.py`), plus `BigQueryMetricsReader` in `src/mcp_server/tools/ops_tools.py` (keeping `DuckDBMetricsReader` and `mock_vllm` intact).
  - Added hermetic Tier 1 eval gate (`benchmarks/eval_gate.py --dry-run`) and live benchmark harness (`benchmarks/run_bench.py`).
  - Added `inference/Dockerfile.{gateway,mcp,vllm}`, `cloudbuild.yaml` targeting `project-f7dbacd9-8e41-418c-8f2` (`us-central1`, Cloud Run L4 GPU `min=0`, BigQuery, Secret Manager), `scripts/setup_gcp.ps1`, `ui/app.py`, and `docs/deployment.md`.

## Next Tasks
1. Upgrade GCP billing (keep $300 credit), set budget alerts, and verify Cloud Run L4 quota (`us-central1`, zonal redundancy off).
2. Run `.\scripts\setup_gcp.ps1`, create `gateway-api-key` secret, and deploy via `gcloud builds submit --config=cloudbuild.yaml .`.
3. Capture live benchmark JSON, demo GIF, dashboard screenshot, BigQuery screenshot, and scale-to-zero Cloud Run metric for `README.md`.
