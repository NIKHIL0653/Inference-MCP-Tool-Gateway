# infer-mcp-gateway

Enterprise Adaptive Inference & MCP Tool Gateway on GCP.

- Adaptive routing between self-hosted `vLLM` (Cloud Run L4 GPU, scale-to-zero) and cloud fallback (`Gemini` / `Groq` OpenAI-compatible API).
- Standalone `FastMCP` server exposing read-only operational tools over Streamable HTTP and `stdio`.
- Structured JSON logging (`structlog`), `OpenTelemetry`, `Langfuse`, and `DuckDB` / `BigQuery` metrics ledger.

> **Status:** Slices 1–3 (scaffold, config, domain layer, standalone FastMCP server + contract tests) complete.

## Local Setup
```powershell
uv sync --extra dev
uv run ruff check src tests
uv run mypy
uv run pytest --cov=src --cov-fail-under=70 -v
```
