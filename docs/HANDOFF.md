# Handoff

## Completed
- **Slice 1 — Scaffold & Config:** Git repo on `main`, Clean Architecture layout, `pyproject.toml` (runtime/dev/gcp/ui extras), `Settings` with `prod` fail-fast validation, `structlog` JSON logging, `AGENTS.md`, CI workflow.
- **Slice 2 — Domain Layer + Unit Tests:** `exceptions.py`, `models.py`, `ports.py`, `circuit_breaker.py`, `router.py`, `cost.py`, `tool_policy.py` + AST import boundary test (100% coverage).
- **Slice 3 — MCP Server (`FastMCP`) + Contract Tests:** 5 read-only operational tools with `MetricsReader` (`DuckDBMetricsReader` + `BigQueryMetricsReader`), `stdio` & Streamable HTTP entrypoint, contract tests.
- **Slice 4 — Gateway API, Clients & `mock_vllm`:** `VLLMClient`, `FallbackLLMClient`, `MCPToolClient`, bearer auth, `X-Request-ID` middleware, JSON + SSE routes, `app.py` factory, `inference/mock_vllm/app.py`, integration tests.
- **Slice 5 — Observability, Metrics Ledger & Eval Gate:** `telemetry.py` (`OpenTelemetry` + optional `Langfuse`), `InMemory`/`JSONL`/`DuckDB`/`BigQuery` sinks (`asyncio.to_thread`), `benchmarks/eval_gate.py --dry-run`.
- **Vertex AI Migration & Hardening:**
  - Async-safe Vertex ADC token refresh (`asyncio.to_thread`) and per-retry header refresh in `VLLMClient`.
  - Cloud Run OIDC ID-token auth (`create_cloud_run_id_token_provider`) wired into `MCPToolClient` for private `mcp-server`.
  - `create_app()` now uses `build_metrics_sink(cfg)` for all backends (`duckdb`, `jsonl`, `bigquery`).
  - Added `tests/unit/test_vertex_and_bigquery.py` (59/59 tests passing, 91.28% coverage; `vertex_auth.py` at 100%, `ops_tools.py` at 97%).
- **Slices 6–7 — Local Parity, Deployment, Benchmarks, UI & Docs:**
  - Added `inference/docker-compose.yml`, `inference/Dockerfile.{gateway,mcp,vllm}`, `cloudbuild.yaml`, `scripts/setup_gcp.ps1`, `benchmarks/run_bench.py`, `ui/app.py`.
  - Added `docs/architecture.md`, `docs/mcp-tools.md`, `docs/setup-guide.md`, `docs/proof-of-work-guide.md`, and finalized `README.md`.
  - Updated `.github/workflows/ci.yml` to lint/format `benchmarks ui` and run `eval_gate.py --dry-run`.

## Next Tasks (Manual / Live Cloud)
1. Run `.\scripts\setup_gcp.ps1`, create `gateway-api-key` secret, and deploy via `gcloud builds submit --config=cloudbuild.yaml .`.
2. Follow `docs/proof-of-work-guide.md` to capture `assets/architecture.png`, `assets/demo.gif`, `assets/dashboard.png`, `assets/bigquery.png`, and `benchmarks/results_vertex_c5.json`.
3. Paste real measured benchmark numbers into `README.md` and uncomment the `assets/demo.gif` embed.
