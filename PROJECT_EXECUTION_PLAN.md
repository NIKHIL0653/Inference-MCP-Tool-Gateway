# Engineering & Execution Plan: `infer-mcp-gateway`
**Enterprise Adaptive Inference & MCP Tool Gateway on GCP**

*Reuses the stack you already know from `Enterprise-CRAG` and `finquery-agent`, adding only **3 new core pieces** (`vLLM`, official Python `mcp` SDK, and Cloud Run GPU) so the project stays clean, fast to build, and easy to explain in interviews.*

---

## 1. Project Concept (Why It Stands Out)
A production-grade **Inference & MCP Gateway** that:
1. **Routes LLM requests adaptively** between a **self-hosted open-weight model (`vLLM` on Cloud Run GPU L4, scale-to-zero)** and a **cloud fallback (`Gemini` / `Groq`)** based on task complexity, latency SLA, token budget, and backend health.
2. **Exposes enterprise operational tools over MCP** (Model Context Protocol, Streamable HTTP + `stdio`) with strict Pydantic schemas, auth/allowlists, timeouts, and audit logging.
3. **Tracks real inference metrics** per request: **TTFT** (time to first token), **p50/p95 latency**, **tokens/sec**, **estimated cost**, **cache hits**, and **fallback rate**—visible in a lightweight `Streamlit + Altair` dashboard and `Langfuse + OpenTelemetry`.

### Portfolio Positioning
Keep these three projects as your core resume trio—each covers a distinct engineering pillar:
1. **`Enterprise-CRAG`** — Retrieval, grounding & evaluation
2. **`finquery-agent`** — Agentic reasoning & structured data (NL2SQL)
3. **`infer-mcp-gateway`** — Model serving, protocol-standard tool integration & cloud infrastructure

Target roles: **AI Engineer / Applied AI Engineer**, **GenAI / LLM Engineer**, **AI Systems / AI Platform Engineer**, and adjacent **LLMOps / MLOps** or AI-focused **Backend Engineer** roles.

### Scope Guardrails (Keeping It Explainable)
To avoid over-engineering, this plan explicitly **excludes**:
- **No GKE / Kubernetes** → Use **Cloud Run + Cloud Build** (matches `finquery-agent/cloudbuild.yaml`, zero cluster ops).
- **No Kafka / Redis Cluster** → Use **FastAPI async + in-memory/bounded queue** (add BigQuery/DuckDB only for the audit/metrics ledger).
- **No custom model training / CUDA** → Use **stock `vLLM` OpenAI-compatible server** with an open-weight model (e.g., `Qwen2.5-7B-Instruct` or `Llama-3.2-3B-Instruct`).

---

## 2. System Architecture (GCP)

```mermaid
flowchart LR
  subgraph Client["Clients & UI"]
    UI["Streamlit + Altair Dashboard"]
    Agent["MCP Client (Claude / Antigravity / Test Client)"]
  end

  subgraph Gateway["GCP Cloud Run: Gateway API (FastAPI)"]
    T["Transport Layer\nREST + SSE + Auth + Request ID"]
    D["Domain Layer\nModel Router + Budget Policy + Circuit Breaker"]
    M["MCP Client Bridge\nTool Discovery + Timeout + Allowlist"]
  end

  subgraph MCP["GCP Cloud Run: MCP Server (FastMCP)"]
    MT["Typed MCP Tools\n(Model Health, Cost Query, Config Diff, Log Search)"]
    MA["Tool Guardrails\nSchema Validation + Read-Only Policy"]
  end

  subgraph Inf["GCP Inference Layer"]
    VLLM["Cloud Run GPU (L4, min=0)\nvLLM OpenAI-Compat Server"]
    CloudLLM["Cloud Fallback APIs\nGemini / Groq"]
  end

  subgraph Data["GCP Observability & Data"]
    LF["Langfuse + OpenTelemetry"]
    BQ["BigQuery\n(Inference Metrics & Audit Ledger)"]
    SM["GCP Secret Manager"]
  end

  UI --> T
  Agent -->|"MCP Streamable HTTP"| MT
  T --> D
  D --> M
  M --> MT
  MT --> MA
  D -->|"Primary (local/cost-opt)"| VLLM
  D -->|"Fallback (cold start / error / complex)"| CloudLLM
  D --> LF
  D --> BQ
  SM -.-> Gateway
  SM -.-> MCP
```

---

## 3. Target Repository Layout

```text
infer-mcp-gateway/
├── README.md                  # 1-page executive showcase (recruiter hook)
├── docs/
│   ├── architecture.md        # Layer boundaries, sequence diagrams, ADRs
│   ├── code-walkthrough.md    # Module-by-module code breakdown with snippets
│   ├── benchmarks.md          # Methodology + raw JSON/CSV results (vLLM vs Gemini)
│   ├── deployment.md          # Reproducible GCP Cloud Run + Cloud Build steps
│   └── mcp-tools.md           # Exposed MCP tool schemas, guardrails, client configs
├── assets/
│   ├── demo.gif               # 45–60s screen recording embedded at top of README
│   ├── architecture.png       # Crisp diagram exported from Mermaid
│   └── dashboard.png          # Screenshot of Streamlit metrics + routing trace
├── src/
│   ├── gateway/
│   │   ├── config.py          # 12-Factor pydantic-settings config
│   │   ├── transport/         # FastAPI routes, SSE, auth, request_id middleware
│   │   ├── domain/            # RouterPolicy, CircuitBreaker, CostCalculator, exceptions
│   │   └── infra/             # VLLMClient, FallbackLLMClient, MCPToolClient, MetricsSink, Telemetry
│   └── mcp_server/
│       ├── server.py          # FastMCP entrypoint (stdio + Streamable HTTP)
│       └── tools/             # Read-only enterprise operational tools
├── inference/
│   ├── Dockerfile.vllm        # Pinned vLLM container (prefix caching, tuned max-model-len)
│   ├── docker-compose.yml     # Local dev parity (mock_vllm / gateway / mcp / ui)
│   └── mock_vllm/             # Stub OpenAI-compat server for GPU-free CI & local dev
├── ui/
│   └── app.py                 # Streamlit + Altair live dashboard
├── benchmarks/
│   └── run_bench.py           # Async httpx concurrency + TTFT benchmark harness
├── tests/
│   ├── unit/                  # Domain logic & config tests
│   ├── contract/              # FastMCP discovery, schema, timeout tests
│   └── integration/           # Gateway SSE, fallback, structured logging tests
├── cloudbuild.yaml            # Artifact Registry + Cloud Run deployment pipeline
└── .github/workflows/ci.yml   # ruff + mypy --strict + pytest --cov
```

---

## 4. Layer-by-Layer Responsibilities

Every layer communicates strictly through **typed interfaces (`Protocol` / Pydantic v2)**—never direct cross-layer imports.

| Layer | Folder | Responsibilities |
| :--- | :--- | :--- |
| **1. Transport** | `src/gateway/transport/` | FastAPI routes (`/v1/chat/completions`, `/v1/route/explain`, `/v1/metrics/summary`, `/healthz`, `/readyz`), SSE streaming via `sse-starlette`, request ID middleware, API-key bearer auth, global exception → HTTP mapping. |
| **2. Domain (Core Logic)** | `src/gateway/domain/` | **Zero cloud/framework imports.** Holds `RouterPolicy` (complexity/token threshold rules), `CircuitBreaker` (`CLOSED → OPEN → HALF_OPEN` state machine for `vLLM`), `CostCalculator`, `ToolCallPolicy` (allowlist & budget caps), and typed domain exceptions (`InferenceTimeoutError`, `BudgetExceededError`, `ToolPolicyError`, `BackendUnavailableError`). |
| **3. Infrastructure** | `src/gateway/infra/` | Implements domain interfaces: `VLLMClient` (async `httpx` + `tenacity` retries + streaming TTFT timer), `FallbackLLMClient` (`Gemini` / `Groq` adapter), `MCPToolClient` (Streamable HTTP client), `MetricsSink` (`BigQuery` writer with local `DuckDB`/JSONL dev fallback), and `Telemetry` (`structlog` + `OpenTelemetry` + `Langfuse`). |
| **4. MCP Server** | `src/mcp_server/` | Standalone **FastMCP** service exposing **4–5 real, read-only enterprise tools** (`get_model_health`, `query_inference_metrics`, `estimate_request_cost`, `search_recent_errors`, `list_routing_rules`). Supports both `stdio` (local Claude/Antigravity demos) and **Streamable HTTP** (Cloud Run). |
| **5. Inference Serving** | `inference/` | `Dockerfile.vllm` (pinned `vLLM` image, quantized/compact model, prefix caching enabled, `--max-model-len` tuned for L4), `docker-compose.yml` for local dev parity, and a `mock_vllm` stub so CI runs without a GPU. |
| **6. Config & Bootstrap** | `src/gateway/config.py` | 12-Factor config via `pydantic-settings` (URLs, timeouts, retry counts, token budgets, backend toggles, GCP project/dataset). Fails fast on missing required settings. |
| **7. Presentation (Demo UI)** | `ui/app.py` | Lightweight `Streamlit + Altair` dashboard calling the Gateway API: live chat with routing explanation badge (`vLLM` vs `Gemini`), TTFT/latency/cost charts, circuit-breaker status, and MCP tool invocation trace. |

---

## 5. Tech Stack Mapping (Reusing Your Existing Stack)

| Component | Used in `Enterprise-CRAG` / `finquery-agent` | Used in `infer-mcp-gateway` |
| :--- | :--- | :--- |
| **Language & Packaging** | Python 3.12, `uv`, `pyproject.toml`, `hatchling` | **Same** |
| **API & Streaming** | `FastAPI`, `uvicorn[standard]`, `sse-starlette`, `httpx` | **Same** |
| **Validation & Config** | `Pydantic v2`, `pydantic-settings`, `python-dotenv` | **Same** |
| **Retries & Logging** | `tenacity`, `structlog` | **Same** |
| **Observability** | `Langfuse`, `opentelemetry-api`, `opentelemetry-sdk` | **Same** |
| **Data / Metrics Store** | `BigQuery` + local `DuckDB` (`finquery-agent`) | **Same** (zero extra infra) |
| **Demo UI** | `Streamlit` + `Altair` (`finquery-agent`) | **Same** |
| **Cloud & CI/CD** | `Docker`, `Artifact Registry`, `Cloud Build` (`cloudbuild.yaml`), `Cloud Run`, `Secret Manager` | **Same** (+ Cloud Run **L4 GPU** service) |
| **Testing & Lint** | `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy --strict` | **Same** |
| **New: Inference Engine** | *(none — hosted APIs only)* | **`vLLM`** (OpenAI-compatible server, continuous batching, prefix caching) |
| **New: Tool Protocol** | *(none — custom Python tools)* | **Official Python `mcp` SDK (`FastMCP`)** (Streamable HTTP + `stdio`) |
| **New: Benchmarking** | *(none)* | **Async `httpx` benchmark script** measuring TTFT, p50/p95 latency, tok/s, error rate under concurrency |

---

## 6. Key Data Flows & Failure Modes (Edge Cases)

1. **Cold-start / GPU unavailable (`vLLM` scale-to-zero):**
   - `VLLMClient` enforces strict connect/TTFT timeouts (e.g., `2.5s` connect, `15s` first token).
   - On timeout or 5xx, `CircuitBreaker` opens after `N` consecutive failures and routes seamlessly to `Gemini`/`Groq`, logging `fallback_reason="circuit_open"` in structured JSON logs and `Langfuse`.
2. **MCP tool timeout or bad arguments:**
   - Gateway enforces per-tool timeout (`5s`) and Pydantic schema validation before forwarding.
   - Tools are **read-only by default**; unknown or denied tool names raise typed `ToolPolicyError` without crashing the chat turn.
3. **Runaway token / cost loop:**
   - `RouterPolicy` caps max tool-call iterations per request (e.g., `3`) and max output tokens; exceeded limits raise `BudgetExceededError` (HTTP `429`).
4. **Streaming client disconnect:**
   - SSE generator catches cancellation cleanly, closes the upstream `httpx` stream, and still flushes partial token/latency metrics to `MetricsSink`.
5. **Local dev without GPU:**
   - `INFERENCE_BACKEND=mock` or fallback API runs the full gateway + MCP server + DuckDB ledger locally in seconds.

---

## 7. Testing, Benchmarking & CI/CD Plan

| Test Type | What It Covers | Runs in CI (no GPU)? |
| :--- | :--- | :---: |
| **Unit tests** | `RouterPolicy` decisions, `CircuitBreaker` state transitions, `CostCalculator`, `ToolCallPolicy` allowlist/budget caps, `pydantic-settings` fail-fast validation. | Yes |
| **MCP contract tests** | Boot `FastMCP` server in-process, verify tool discovery, JSON schema validity, happy path, invalid arg rejection, and timeout handling. | Yes |
| **Gateway integration tests** | FastAPI `TestClient` / `httpx.AsyncClient` against mocked `vLLM` + mocked fallback: SSE streaming, TTFT recording, fallback trigger on `503`/timeout, structured JSON logs with `request_id`. | Yes |
| **Eval & Benchmark gate** | Fixed prompt set measuring routing accuracy, tool-call selection accuracy, **TTFT / p95 / tokens/sec** (run on GCP L4 GPU vs `Gemini` and save raw results to `docs/benchmarks.md`). | Manual / nightly on GPU |
| **Static checks** | `ruff check`, `mypy --strict`, `pytest --cov --cov-fail-under=70`. | Yes (GitHub Actions) |
| **Deployment** | `cloudbuild.yaml` builds & pushes 3 images (`gateway`, `mcp-server`, `vllm`) to Artifact Registry and deploys to Cloud Run with secrets from Secret Manager (`--min-instances=0`). | On merge to `main` |

---

## 8. Execution Order (Vertical Slices)

Commit each slice cleanly (PR-style commit history—hiring managers inspect commits):

1. **Slice 1 — Scaffold & Config:** `pyproject.toml`, Clean Architecture folders, `pydantic-settings`, `structlog`, `pytest`/`ruff`/`mypy` GitHub Actions CI.
2. **Slice 2 — Domain Layer + Unit Tests:** `RouterPolicy`, `CircuitBreaker`, `CostCalculator`, `ToolCallPolicy`, typed domain exceptions.
3. **Slice 3 — MCP Server (`FastMCP`):** 4–5 read-only tools + `stdio` and Streamable HTTP + contract tests.
4. **Slice 4 — Gateway API + Clients:** `VLLMClient`, `FallbackLLMClient`, `MCPToolClient`, FastAPI routes + SSE streaming + `mock_vllm` integration tests.
5. **Slice 5 — Observability & Metrics Ledger:** `OpenTelemetry` + `Langfuse` traces + `DuckDB` (dev) / `BigQuery` (GCP) metrics sink.
6. **Slice 6 — GCP Deployment:** `Dockerfile`s + `cloudbuild.yaml` → deploy Gateway & MCP Server (CPU, `min=0`) + `vLLM` (Cloud Run L4 GPU, `min=0`).
7. **Slice 7 — Benchmarks & Demo UI:** Run concurrency benchmark (`vLLM` vs `Gemini` on GPU for ~20 min, then scale back to `min=0`), wire up `Streamlit + Altair` dashboard, and execute the Documentation Plan (`DOCUMENTATION_PLAN.md`).

---

## 9. Target Resume Bullets (Earn These From the Finished Repo)
- *Architected a layered AI Inference & MCP Gateway on **GCP (Cloud Run, Cloud Build, Artifact Registry, BigQuery, Secret Manager)** with **FastAPI**, **Pydantic v2**, and **Clean Architecture** separating transport, routing domain, and infrastructure.*
- *Self-hosted an open-weight LLM via **vLLM** on **Cloud Run GPU (L4, scale-to-zero)** with adaptive routing, circuit-breaker fallback to **Gemini/Groq**, and SSE streaming—instrumented with **Langfuse**, **OpenTelemetry**, and **structlog** for TTFT, p95 latency, and cost tracking.*
- *Built a standalone **Model Context Protocol (MCP)** server using **FastMCP** (Streamable HTTP & `stdio`) exposing schema-validated, policy-gated operational tools with timeout enforcement and automated contract tests.*
