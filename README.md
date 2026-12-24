# `infer-mcp-gateway`

**Enterprise Adaptive Inference & MCP Tool Gateway on GCP**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![MCP](https://img.shields.io/badge/Protocol-FastMCP-black)
![GCP Cloud Run](https://img.shields.io/badge/GCP-Cloud%20Run%20%7C%20Vertex%20AI%20%7C%20BigQuery-4285F4?logo=googlecloud&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-59%20passed%20%7C%2091.3%25%20cov-brightgreen)

## Project Overview

`infer-mcp-gateway` is a lightweight LLM serving and observability gateway built with **Clean Architecture** (`Transport → Domain ← Infrastructure`). It routes OpenAI-compatible chat requests adaptively between a primary backend (**Vertex AI via IAM/ADC** or self-hosted **vLLM**) and a fallback cloud model, tracks latency/TTFT/cost in **BigQuery, DuckDB, or JSONL**, and exposes **5 read-only operational tools** via a standalone **FastMCP** server.

## Problem It Solves

| Challenge | How this gateway solves it |
| :--- | :--- |
| **Static API keys & vendor lock-in** | Uses OpenAI-compatible endpoints and GCP IAM/ADC token refresh (zero static LLM keys in prod). |
| **Cold starts & backend outages** | Thread-safe `CircuitBreaker` (`CLOSED → OPEN → HALF_OPEN`) fails over to a backup model automatically. |
| **Unbounded cost & latency** | `RouterPolicy` routes simple traffic to a low-cost primary model and complex/tight-SLA traffic to fallback, with token caps. |
| **Blind production ops** | Emits `X-Request-ID` structured JSON logs, calculates itemized USD cost/savings, and exposes read-only MCP ops tools for AI agents. |
| **No GPU for CI / local dev** | Includes `mock_vllm` with a `/admin/chaos` failure toggle for GPU-free parity tests. |

---

## End-to-End Architecture

```mermaid
flowchart LR
  Caller["App / CLI / Streamlit UI"] -->|"Bearer Key + X-Request-ID"| GW

  subgraph GW["Gateway API (FastAPI)"]
    T["Transport Layer\nRoutes · SSE · Auth · Middleware"]
    D["Domain Layer\nRouter · CircuitBreaker · Cost · ToolPolicy"]
    I["Infrastructure Layer\nHTTP Clients · Auth · Metrics · Logs"]
    T --> D --> I
  end

  I -->|"Primary"| P["Vertex AI (ADC)\nor vLLM / mock_vllm"]
  I -->|"Fallback"| F["Fallback API\nVertex AI / Gemini / Groq"]
  I -->|"Writes"| DB[("BigQuery / DuckDB / JSONL")]
  I -->|"JSON Logs"| LOG["structlog"]

  Agent["MCP Client / Agent"] -->|"stdio or HTTP"| MCP["MCP Server (FastMCP)\n5 Read-Only Ops Tools"]
  MCP -->|"Reads"| DB
```

---

## Request Data Flow

```mermaid
sequenceDiagram
  autonumber
  actor C as Caller
  participant T as Transport (FastAPI)
  participant D as Domain (Policy + Breaker)
  participant P as Primary Backend
  participant F as Fallback Backend
  participant S as MetricsSink (BQ/DuckDB/JSONL)

  C->>T: POST /v1/chat/completions (Bearer key)
  T->>T: Assign X-Request-ID & verify API key
  T->>D: Validate max_tokens & select route
  D-->>T: RouteDecision (backend, model, reason)

  alt Primary selected and circuit allows
    T->>P: Forward completion / stream
    alt Success
      P-->>T: Response + token usage
      T->>D: record_success()
    else Backend unavailable / timeout
      P-->>T: Error
      T->>D: record_failure() (may OPEN circuit)
      T->>F: Retry on fallback backend
      F-->>T: Response + fallback_reason
    end
  else Fallback selected or circuit OPEN
    T->>F: Forward to fallback backend
    F-->>T: Response + fallback_reason
  end

  T->>S: Record latency, TTFT, tokens, cost & savings
  T-->>C: JSON response or SSE stream + X-Request-ID
```

---

## Layer-by-Layer Breakdown

### 1. Transport Layer (`src/gateway/transport/`)

Handles HTTP concerns only: authentication, request correlation, validation, SSE streaming, and error formatting.

```mermaid
flowchart LR
  Req["HTTP Request"] --> MW["RequestIDMiddleware\nAttach X-Request-ID + timing"]
  MW --> Auth["auth.py\nConstant-time Bearer check"]
  Auth --> Routes["routes.py\n/healthz · /readyz\n/v1/route/explain\n/v1/chat/completions\n/v1/metrics/summary"]
  Routes --> Err["Exception Handler\nGatewayError -> JSON"]
```

- **`middleware.py`** — Propagates `X-Request-ID`, binds `structlog` context, and converts typed `GatewayError` exceptions to structured JSON.
- **`auth.py`** — Verifies Bearer API key using `hmac.compare_digest` and derives a hashed `caller_id` (`key:<hash>`).
- **`routes.py`** — Exposes health probes, route explanation, caller-scoped metrics summary, and JSON/SSE chat completions with fallback orchestration.

### 2. Domain Layer (`src/gateway/domain/`)

Pure Python business logic with **zero** HTTP, cloud, or framework imports (enforced by an AST unit test).

```mermaid
stateDiagram-v2
  [*] --> CLOSED
  CLOSED --> OPEN: consecutive failures >= threshold
  OPEN --> HALF_OPEN: recovery_timeout_s elapsed
  HALF_OPEN --> CLOSED: single probe succeeds
  HALF_OPEN --> OPEN: single probe fails
```

- **`router.py` (`RouterPolicy`)** — Chooses primary vs. fallback based on caller hints, prompt token estimate, latency SLA, and circuit state.
- **`circuit_breaker.py` (`CircuitBreaker`)** — Thread-safe `CLOSED → OPEN → HALF_OPEN` state machine with single-probe recovery.
- **`cost.py` (`CostCalculator`)** — Computes itemized USD cost and savings versus the baseline fallback model.
- **`tool_policy.py` (`ToolCallPolicy`)** — Enforces read-only MCP tool allowlists, max tool calls, and max output tokens.
- **`ports.py` / `models.py` / `exceptions.py`** — `Protocol` interfaces (`LLMBackend`, `MCPBridge`, `MetricsSink`), frozen Pydantic v2 DTOs, and typed exceptions.

### 3. Infrastructure Layer (`src/gateway/infra/`)

Implements domain `Protocol` ports for external I/O, auth, storage, and logging.

```mermaid
flowchart TD
  Ports["Domain Ports\nLLMBackend · MetricsSink · MCPBridge"]
  Ports --> VLLM["vllm_client.py\nOpenAI-compat HTTP + tenacity retries + SSE"]
  Ports --> Sink["metrics_sink.py\nBigQuery · DuckDB · JSONL · InMemory"]
  Ports --> MCPC["mcp_client.py\nStreamable HTTP client + allowlist + timeout"]
  VLLM --> VAuth["vertex_auth.py\nThread-safe ADC OAuth & Cloud Run ID tokens"]
  MCPC --> VAuth
  Log["logging.py\nstructlog JSON/console"]
  Tel["telemetry.py\nOpenTelemetry setup"]
```

- **`vllm_client.py` / `fallback_client.py`** — Async `httpx` OpenAI-compatible client with bounded retries, dynamic token refresh per attempt, and SSE parsing.
- **`vertex_auth.py`** — Mint/refresh GCP OAuth tokens (Vertex AI) and OIDC ID tokens (private Cloud Run MCP server) off the event loop via `asyncio.to_thread`.
- **`metrics_sink.py`** — Pluggable ledger backends (`BigQueryMetricsSink`, `DuckDBMetricsSink`, `JSONLMetricsSink`, `InMemoryMetricsSink`).
- **`logging.py` / `telemetry.py`** — Structured JSON logging with `structlog` and OpenTelemetry `TracerProvider` initialization.

### 4. MCP Server (`src/mcp_server/`)

Standalone `FastMCP` server (`stdio` or Streamable HTTP) exposing read-only operational visibility to AI agents.

```mermaid
flowchart LR
  Agent["Agent / MCP Client"] --> Server["server.py (FastMCP)"]
  Server --> Ops["ops_tools.py (OpsToolService)"]
  Ops --> T1["get_model_health"]
  Ops --> T2["query_inference_metrics"]
  Ops --> T3["estimate_request_cost"]
  Ops --> T4["search_recent_errors"]
  Ops --> T5["list_routing_rules"]
  T2 & T4 --> Reader["DuckDB / BigQuery Reader"]
```

- Every tool uses strict Pydantic v2 input/output schemas in **`schemas.py`**.
- All queries are read-only and parameterized against BigQuery or DuckDB.

---

## Quickstart

### Local GPU-Free (Docker Compose)
```powershell
docker compose -f inference/docker-compose.yml up --build
```
- Gateway API: `http://localhost:8000` (`Authorization: Bearer dev-local-key`)
- MCP Server: `http://localhost:8002/mcp`
- Streamlit UI: `http://localhost:8501`

### Direct via `uv` (Checks & Tests)
```powershell
uv sync --extra dev --extra ui
uv run --no-sync ruff check src tests inference benchmarks ui
uv run --no-sync mypy
uv run --no-sync pytest --cov=src --cov-fail-under=70 -v
uv run --no-sync python benchmarks/eval_gate.py --dry-run
```

### GCP Cloud Run Deployment
See [docs/setup-guide.md](docs/setup-guide.md) and [docs/deployment.md](docs/deployment.md).

---

## Verification Baseline

| Gate | Result |
| :--- | :--- |
| `ruff check` & `ruff format --check` | **PASS** (0 issues) |
| `mypy` (`strict = true`) | **PASS** (0 issues) |
| `pytest --cov=src --cov-fail-under=70` | **PASS** (59/59 passed, **91.28%** cov) |
| `benchmarks/eval_gate.py --dry-run` | **PASS** (9/9 checks passed) |

---

## Docs
- [docs/setup-guide.md](docs/setup-guide.md) — Local, Docker Compose & GCP setup
- [docs/architecture.md](docs/architecture.md) — Detailed diagrams, interfaces & ADRs
- [docs/mcp-tools.md](docs/mcp-tools.md) — MCP tool catalog & client configs
- [docs/deployment.md](docs/deployment.md) — GCP Cloud Run deployment commands
- [docs/proof-of-work-guide.md](docs/proof-of-work-guide.md) — Live benchmarks, logs & demo capture
- [docs/HANDOFF.md](docs/HANDOFF.md) — Current state & next steps
