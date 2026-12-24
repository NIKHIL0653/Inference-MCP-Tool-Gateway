# Architecture: `infer-mcp-gateway`

`infer-mcp-gateway` follows **Clean Architecture** (`Transport → Domain ← Infrastructure`). The domain layer (`src/gateway/domain/`) contains zero cloud, HTTP, or web framework imports (enforced by an AST unit test in `tests/unit/test_domain_exceptions.py`).

## System Diagram

```mermaid
flowchart LR
  UI["Streamlit + Altair Dashboard"] --> T
  Agent["MCP Client (stdio / Streamable HTTP)"] --> MT

  subgraph Gateway["Gateway API (FastAPI on Cloud Run)"]
    T["Transport Layer\nRoutes + SSE + Bearer Auth + X-Request-ID"]
    D["Domain Layer (Pure Python)\nRouterPolicy + CircuitBreaker + CostCalculator + ToolCallPolicy"]
    I["Infrastructure Layer\nVLLMClient + FallbackLLMClient + MCPToolClient + MetricsSink + Telemetry"]
  end

  subgraph MCP["MCP Server (FastMCP on Cloud Run)"]
    MT["5 Read-Only Ops Tools\nPydantic Validation + Timeouts"]
  end

  subgraph Inf["Inference Backends"]
    VLLM["Vertex AI OpenAI-Compat (ADC)\nor vLLM Cloud Run L4 GPU / mock_vllm"]
    FB["Fallback API\nVertex AI / Gemini / Groq"]
  end

  subgraph Obs["Observability & Storage"]
    LOG["structlog JSON + OTel + Langfuse"]
    STORE["BigQuery (GCP) / DuckDB / JSONL"]
  end

  T --> D --> I
  I -->|"Primary"| VLLM
  I -->|"Fallback"| FB
  I -->|"Streamable HTTP (+ IAM ID token)"| MT
  I --> LOG
  I --> STORE
  MT --> STORE
```

## Request Sequence (Happy Path & Circuit-Breaker Fallback)

```mermaid
sequenceDiagram
  autonumber
  participant C as Client / UI
  participant T as Transport (FastAPI)
  participant D as Domain (Router + CB)
  participant P as Primary Backend
  participant F as Fallback Backend
  participant S as MetricsSink

  C->>T: POST /v1/chat/completions (Bearer key)
  T->>T: Verify API key (constant-time) -> caller_id
  T->>D: validate_output_tokens() & select_backend(cb.state)
  alt Primary allowed (CLOSED or HALF_OPEN probe)
    T->>P: complete()/stream() with X-Request-ID + ADC token
    alt Primary succeeds
      P-->>T: Response / SSE chunks (TTFT captured)
      T->>D: record_success()
      T->>S: record(InferenceMetric, status="ok")
      T-->>C: 200 OK / SSE stream
    else Primary 503 or timeout
      P-->>T: BackendUnavailableError / InferenceTimeoutError
      T->>D: record_failure() (opens CB at threshold)
      T->>F: complete() fallback
      F-->>T: Fallback response
      T->>S: record(fallback_reason="primary_*")
      T-->>C: 200 OK (fallback_reason set)
    end
  else Circuit OPEN or complexity/SLA threshold hit
    T->>F: complete() directly (reason="circuit_open" / etc.)
    F-->>T: Fallback response
    T->>S: record(fallback_reason=decision.reason)
    T-->>C: 200 OK
  end
```

## Key Interfaces (`src/gateway/domain/ports.py`)

| Protocol | Implementations | Responsibility |
| :--- | :--- | :--- |
| `LLMBackend` | `VLLMClient`, `FallbackLLMClient` | Non-streaming `complete()` and streaming `stream()` over OpenAI-compatible HTTP/SSE |
| `MCPBridge` | `MCPToolClient` | Policy-gated Streamable HTTP tool discovery and invocation with timeouts |
| `MetricsSink` | `InMemoryMetricsSink`, `JSONLMetricsSink`, `DuckDBMetricsSink`, `BigQueryMetricsSink` | Async-safe metrics recording (`asyncio.to_thread` for blocking SDKs) and caller-scoped summaries |

## Architectural Decision Records (ADRs)

1. **Vertex AI OpenAI-Compat (ADC) first, `vLLM` L4 GPU optional:**
   - Avoids GPU quota blockers while keeping the exact same `VLLMClient` OpenAI-compatible wire contract. `inference/Dockerfile.vllm` stays ready when L4 quota is enabled.
2. **Cloud Run (`min=0`) over GKE:**
   - Zero cluster management overhead and near-\$0 idle cost for portfolio/staging workloads.
3. **Circuit Breaker + Fallback over blind retries:**
   - Prevents cascading timeouts during cold starts or outages; transitions `CLOSED → OPEN → HALF_OPEN` with single-probe recovery.
4. **Official `FastMCP` SDK over custom tool JSON glue:**
   - Standardizes discovery, Pydantic schema validation, and transport parity (`stdio` for local agents + Streamable HTTP for Cloud Run).
5. **Async-safe IAM token refresh (`asyncio.to_thread`):**
   - Prevents `google-auth` HTTP token refreshes from blocking the FastAPI event loop and refreshes headers per retry attempt.
6. **Private Cloud Run `mcp-server` with OIDC ID-token auth:**
   - `mcp-server` deploys with `--no-allow-unauthenticated`; `gateway-api` automatically mints IAM ID tokens when `USE_VERTEX_ADC=true` and `MCP_SERVER_URL` uses `https://`.

## Failure Modes & Mitigations

| Failure Mode | Mitigation |
| :--- | :--- |
| Primary `503` / cold start / timeout | Bounded `tenacity` backoff + `CircuitBreaker` opens and routes to fallback |
| Both backends unavailable | Returns HTTP `503` JSON error with `request_id` and records `status="error"` |
| Runaway token / tool loop | `ToolCallPolicy` caps output tokens (`429`) and tool-call iterations per request |
| Disallowed MCP tool call | Raises `ToolPolicyError` (`403`) before sending any network request |
| Slow MCP tool | `asyncio.wait_for(..., timeout=mcp_tool_timeout_s)` raises `InferenceTimeoutError` (`504`) |
| Streaming client disconnect | `asyncio.CancelledError` closes upstream `httpx` stream and flushes partial `cancelled` metric |
