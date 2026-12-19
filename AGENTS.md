# AGENTS.md

Repo instructions for coding agents working on `infer-mcp-gateway`.

## Stack
- Python 3.12+, `uv`, `hatchling` (`pyproject.toml` with optional extras: `dev`, `gcp`, `ui`)
- Gateway: `FastAPI`, `sse-starlette`, `httpx` (OpenAI-compatible client for `vLLM`, `Gemini`, `Groq`), `Pydantic v2`, `pydantic-settings`, `tenacity`, `structlog`
- Tool protocol: official Python `mcp` SDK (`FastMCP`, Streamable HTTP + `stdio`)
- Metrics & tracing: `DuckDB` (dev) / `BigQuery` (GCP optional extra), `OpenTelemetry`, `Langfuse`
- UI: `Streamlit` + `Altair` (optional extra `ui`)

## Commands
Always use `uv run` (bare `python.exe` may be blocked on Windows):
```powershell
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy
uv run pytest --cov=src --cov-fail-under=70 -v
```

## Architecture Invariants
- Clean Architecture: `transport -> domain <- infra`. `src/gateway/domain/` must never import cloud, HTTP, or web framework libraries.
- Strict typing everywhere (`mypy --strict`); avoid `Any` without a justification comment.
- 12-Factor config in `src/gateway/config.py`; fail fast on missing secrets in `prod`.
- Never use `print()`—use `gateway.infra.logging.get_logger()` for structured JSON logs.
- Wrap blocking `DuckDB` / `BigQuery` SDK calls in `asyncio.to_thread()` inside `async def` code.
- Derive caller identity only from verified auth dependencies, never from request JSON fields.
