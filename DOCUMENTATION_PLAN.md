# Documentation, Proof-of-Work & Obsidian KB Plan
**Companion to `PROJECT_EXECUTION_PLAN.md` for `infer-mcp-gateway`**

*Designed to win three audiences without bloat: **recruiters (30-second scan)**, **senior engineers (5-minute deep dive)**, and **you in interviews**.*

---

## 1. Public GitHub Documentation (`README.md` + `docs/`)

| File | Audience | Goal |
| :--- | :--- | :--- |
| `README.md` | Recruiters + Engineers | Above-the-fold proof: green CI badge, embedded `demo.gif`, architecture diagram, real benchmark table (`vLLM` vs `Gemini`), 4–5 key engineering decisions, and 30-second local Quickstart (`mock_vllm`). |
| `docs/architecture.md` | Senior Engineers | Clean Architecture layer diagram, sequence diagram (happy path + fallback), interface boundaries (`Protocol` contracts), failure modes, and **ADRs (why X over Y)** (Cloud Run GPU vs GKE, Circuit Breaker vs simple retry, FastMCP vs custom tools). |
| `docs/code-walkthrough.md` | Senior Engineers & You | **Module-by-module code breakdown with short, annotated snippets** (10–25 lines each) linking directly to real files & line numbers—so readers see code quality without hunting through folders. |
| `docs/benchmarks.md` | Hiring Managers | Exact benchmark methodology, hardware spec (Cloud Run L4, `--max-model-len`, concurrency levels), committed raw JSON/CSV results, and TTFT/p95/cost charts. |
| `docs/deployment.md` | Engineers reproducing | Step-by-step GCP setup (`Artifact Registry`, `Secret Manager`, `Cloud Build`, `Cloud Run` CPU + L4 GPU scale-to-zero) and teardown command to keep cost near \$0. |
| `docs/mcp-tools.md` | AI Engineers | Catalog of every exposed MCP tool, input/output Pydantic schema, read-only guardrail policy, timeout, and example client config (`stdio` + Streamable HTTP). |

---

## 2. Winning `README.md` Blueprint (Top to Bottom)

Put proof **above the fold** so nobody has to scroll to be impressed:

1. **Title + 1-line pitch + badges:** Green CI badge, Python 3.12, FastAPI, vLLM, MCP, GCP Cloud Run, License.
2. **Embedded `assets/demo.gif` (45–60s):** Auto-playing recording showing routing to `vLLM`, an MCP tool call, and automatic fallback when `vLLM` is unavailable.
3. **Architecture diagram (`assets/architecture.png`):** Clean boxes with clear layer labels (`Transport → Domain → Infrastructure`, `MCP Server`, `vLLM GPU / Fallback`, `Langfuse + BigQuery`).
4. **Measured benchmark table (generated strictly from `benchmarks/run_bench.py`):**

   | Backend | Model | Concurrency | TTFT (p50) | Latency (p95) | Throughput (tok/s) | Est. Cost / 1M tok |
   | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
   | `vLLM` (Cloud Run L4) | `Qwen2.5-7B` | 10 | *(measured)* | *(measured)* | *(measured)* | *(measured)* |
   | Fallback API | `Gemini` | 10 | *(measured)* | *(measured)* | *(measured)* | *(measured)* |

5. **Key Engineering Decisions (4–5 crisp bullets):**
   - Why **Cloud Run GPU (`min=0`)** over GKE (cost & ops tradeoff)
   - Why **Circuit Breaker + Fallback** (cold-start resilience)
   - Why **Clean Architecture** (testable domain with zero cloud imports, mockable CI)
   - Why **MCP (`FastMCP`)** with read-only allowlists & timeouts (security)
6. **Sample Observability Evidence:** 1 screenshot of a **Langfuse trace** (router → MCP tool → LLM span → latency) + 1 snippet of a **structured JSON log** (`request_id`, `backend`, `ttft_ms`, `fallback_reason`).
7. **Quickstart (Copy-Pasteable):**
   - *No GPU path:* `docker compose up` (`mock_vllm` + gateway + MCP + Streamlit in 30s).
   - *GCP path:* link to `docs/deployment.md`.
8. **Optional backup link:** 90-second unlisted YouTube/Loom walkthrough so reviewers can always see the live system even when Cloud Run services are scaled to zero.

---

## 3. Planned Code-Wise Breakdown (`docs/code-walkthrough.md`)

Once the code is written, `docs/code-walkthrough.md` will document **every layer** with one focused snippet per core mechanism (copied verbatim from the finished repo—never pseudocode):

| Layer / File | What the Doc Explains | Key Code Snippet Included |
| :--- | :--- | :--- |
| `src/gateway/config.py` | 12-Factor validation, fail-fast startup | `Settings(BaseSettings)` with typed timeouts, retry caps, backend toggle, and GCP vars |
| `src/gateway/domain/exceptions.py` | Explicit error hierarchy (no swallowed errors) | `DomainError` subclasses (`InferenceTimeoutError`, `BudgetExceededError`, `ToolPolicyError`, `BackendUnavailableError`) |
| `src/gateway/domain/router.py` | Adaptive routing with zero cloud imports | `RouterPolicy.select_backend(request)` returning backend + structured `reason` string |
| `src/gateway/domain/circuit_breaker.py` | Cold-start & outage resilience | `CLOSED → OPEN → HALF_OPEN` transition logic and failure threshold |
| `src/gateway/infra/vllm_client.py` | Streaming inference + TTFT measurement | Async `httpx` stream loop capturing `ttft_ms`, `tenacity` retries, and clean disconnect handling |
| `src/gateway/infra/mcp_client.py` | Policy-gated MCP bridge | Allowlist check + `asyncio.wait_for(..., timeout)` wrapping tool invocation |
| `src/gateway/transport/routes.py` | Thin FastAPI transport + SSE | `/v1/chat/completions` streaming via `sse-starlette` with `request_id` context & error→HTTP mapping |
| `src/gateway/infra/telemetry.py` | Structured observability | `structlog` JSON log binding + `OpenTelemetry` span + `Langfuse` trace helper |
| `src/mcp_server/server.py` | Standalone `FastMCP` server | Typed `@mcp.tool()` registration with Pydantic input/output models + `stdio` / HTTP entrypoints |
| `tests/` | Proof of correctness without a GPU | One snippet each of a `CircuitBreaker` unit test, an MCP contract test, and a fallback integration test |

---

## 4. Obsidian Knowledge Base Plan (via `interview-kb-builder`)

After implementation and benchmarks are complete, run the **`interview-kb-builder`** skill on the finished repository to generate your **9-file interview vault** at:
`C:\Users\nikhil\iCloudDrive\iCloud~md~obsidian\Knowledge Base\kb\infer-mcp-gateway\`

| # | File | Purpose for Interview Prep |
| :---: | :--- | :--- |
| 1 | `README.md` | Vault overview, source repo path, file index, and 3-step pre-interview review checklist. |
| 2 | `00 - infer-mcp-gateway Hub.md` | Map of Content (MOC) with `[[wikilinks]]` to all notes + 4–5 memorized Quick Facts (verified metrics, stack, limits). |
| 3 | `01 - Project Overview.md` | Problem solved, core features, and full tech stack table (*reused vs new*). |
| 4 | `02 - System Architecture.md` | High-level GCP Mermaid `flowchart`, layer/request-routing Mermaid diagram, and **"Why Each Architectural Choice Was Made"** (Why + Benefit). |
| 5 | `03 - Data and Query Flow.md` | End-to-end Mermaid `sequenceDiagram` (happy path + `vLLM` fallback path), MCP tool security/allowlist flow, and observability/logging notes. |
| 6 | `04 - File-Wise Functionality Breakdown.md` | Clean module tables explaining every file's responsibility in 1 line. |
| 7 | `05 - Interview Pitch & Storytelling.md` | **30-second pitch**, **2-minute architectural pitch**, and **3 STAR stories** (cold-start circuit breaker, MCP safety/timeouts, benchmark-driven routing). |
| 8 | `06 - Q&A Handbook.md` | **10 self-contained Q&As** (2–4 crisp sentences each) covering: Clean Architecture boundaries, `vLLM` continuous batching/prefix caching, Cloud Run GPU vs GKE, circuit breaker tuning, MCP vs REST/custom tools, prompt injection/tool safety, TTFT vs throughput, cost controls, mocking GPU in CI, and scaling bottlenecks. |
| 9 | `resume.md` | **5 non-jargon HR/recruiter bullets** + **5 technical/architecture ATS bullets** + grouped ATS keywords (`Core AI`, `Inference/MCP`, `GCP/Cloud`, `Engineering Practices`). |

---

## 5. How to Prepare & Deliver the 2–3 Minute Demo

Follow this **4-act story** (both for recording `demo.gif` / Loom and for live interviews):

1. **Act 1 — Problem & Diagram (20s):**
   *"Most LLM apps hit one hosted API with custom tool glue. I built a gateway that owns serving, routing, standardized MCP tools, and resilience on GCP."* (Point to `assets/architecture.png`.)
2. **Act 2 — Happy Path + Live Trace (45s):**
   Send a prompt in the Streamlit UI → show the **routing badge** (`vLLM` vs `Gemini`), the **MCP tool call** (`get_model_health` or `query_inference_metrics`), and the **TTFT/cost chart** update. Open the matching **Langfuse trace** for 5 seconds.
3. **Act 3 — Break It on Purpose (45s — the senior engineer moment):**
   Trigger a simulated `vLLM` timeout/503 → show the **circuit breaker trip** (`OPEN`), the request **automatically falling back to Gemini** without failing the user, and the structured JSON log showing `fallback_reason="circuit_open"`.
4. **Act 4 — Proof & Numbers (20s):**
   Show the green **CI test run** (including MCP contract tests) and the **benchmark table** comparing `vLLM` vs `Gemini` latency/cost.

*(Backup rule: always keep the pre-recorded `demo.gif` and Loom link open in a tab in case live Wi-Fi or GCP cold-start stalls during an interview.)*

---

## 6. When Each Doc Gets Written (Zero Stale Docs)

Documentation is written **after each slice stabilizes** so every snippet, diagram, and metric matches the actual code:

1. **Slice 1 (Scaffold):** Stub `README.md` + CI badge workflow.
2. **Slices 2–5 (Domain → MCP → Gateway → Observability):** Write `docs/architecture.md` and `docs/mcp-tools.md` once contracts stabilize.
3. **Slice 6 (GCP Deploy):** Write `docs/deployment.md` using the exact `cloudbuild.yaml` and commands that worked.
4. **Slice 7 (Benchmarks + UI):** Commit raw results → write `docs/benchmarks.md`, record `demo.gif`, export `architecture.png`, and finalize `README.md`.
5. **Final Step (Code Walkthrough + Interview Prep):** Generate `docs/code-walkthrough.md` from actual files, then run **`interview-kb-builder`** to create all 9 Obsidian notes grounded in the finished repo.
