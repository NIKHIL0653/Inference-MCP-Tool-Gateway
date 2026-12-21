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

## Next Tasks
1. **Slice 4 — Gateway API + Clients:** `VLLMClient`, `FallbackLLMClient` (Gemini/Groq OpenAI-compat), `MCPToolClient`, FastAPI routes + SSE + `mock_vllm` + integration tests.
2. **Slice 5 — Observability & Metrics Ledger:** `OpenTelemetry` + `Langfuse` + `DuckDB`/`BigQuery` sink (`asyncio.to_thread`) + hermetic `eval_gate.py --dry-run`.
3. **Slice 6 — Containers & GCP Deployment:** `Dockerfile`s, `docker-compose.yml`, `cloudbuild.yaml`.
4. **Slice 7 — Benchmarks, Demo UI & Docs:** `benchmarks/run_bench.py`, `ui/app.py`, final docs.
