# Setup Guide: `infer-mcp-gateway`

Complete step-by-step setup for **Option A (Local GPU-Free)**, **Option B (Docker Compose)**, and **Option C (GCP Cloud Run + Vertex AI + BigQuery)**.

---

## Prerequisites
- **Python 3.12+** & **[`uv`](https://docs.astral.sh/uv/)** (always run Python commands via `uv run`).
- **Docker Desktop** *(only for Option B)*.
- **Google Cloud CLI (`gcloud`)** + billed GCP project *(only for Option C)*.

Install dependencies once:
```powershell
uv sync --extra dev --extra ui
```
*(Add `--extra gcp` if you want to run BigQuery or Vertex AI ADC directly from your laptop.)*

---

## Option A: Local GPU-Free Setup (Fastest — 4 Terminals)

Copy `.env.example` to `.env` if you want custom settings, or pass env vars inline:

**Terminal 1 — Mock `vLLM` server (port `8001`):**
```powershell
uv run --no-sync uvicorn inference.mock_vllm.app:app --host 0.0.0.0 --port 8001
```

**Terminal 2 — Standalone `FastMCP` server (port `8002`):**
```powershell
$env:METRICS_BACKEND="duckdb"
$env:DUCKDB_PATH="data/metrics.duckdb"
uv run --no-sync python -m mcp_server.server --transport streamable-http --host 0.0.0.0 --port 8002
```

**Terminal 3 — Gateway API (port `8000`):**
```powershell
$env:APP_ENV="local"
$env:LOG_FORMAT="json"
$env:GATEWAY_API_KEY="dev-local-key"
$env:USE_VERTEX_ADC="false"
$env:INFERENCE_BACKEND="vllm"
$env:VLLM_BASE_URL="http://localhost:8001/v1"
$env:FALLBACK_BASE_URL="http://localhost:8001/v1"
$env:MCP_SERVER_URL="http://localhost:8002/mcp"
$env:METRICS_BACKEND="duckdb"
$env:DUCKDB_PATH="data/metrics.duckdb"
uv run --no-sync uvicorn gateway.app:create_app --factory --host 0.0.0.0 --port 8000
```

**Terminal 4 — Streamlit + Altair Dashboard (port `8501`):**
```powershell
uv run --no-sync streamlit run ui/app.py
```

Verify health:
```powershell
curl.exe http://localhost:8000/readyz
```

---

## Option B: Docker Compose Parity Stack

Runs `mock-vllm`, `mcp-server`, `gateway-api`, and `ui` together on a shared `gateway-data` DuckDB volume:
```powershell
docker compose -f inference/docker-compose.yml up --build
```
- Gateway API: `http://localhost:8000` (`Authorization: Bearer dev-local-key`)
- MCP Server: `http://localhost:8002/mcp`
- Mock `vLLM`: `http://localhost:8001` (chaos toggle: `POST /admin/chaos`)
- Dashboard: `http://localhost:8501`

Stop and clean up:
```powershell
docker compose -f inference/docker-compose.yml down -v
```

---

## Option C: GCP Deployment (Cloud Run + Vertex AI + BigQuery)

Target config in `cloudbuild.yaml`: scale-to-zero (`--min-instances=0`) CPU services using **Vertex AI (`google/gemini-2.0-flash-001`) via IAM/ADC** (zero static LLM API keys, zero GPU quota required).

### 1. Authenticate & Bootstrap GCP (One-Time)
```powershell
gcloud auth login
.\scripts\setup_gcp.ps1
```
This enables `run`, `cloudbuild`, `artifactregistry`, `bigquery`, `secretmanager`, and `aiplatform`, grants IAM roles, creates the Artifact Registry repo, and creates the `infer_mcp_gateway.inference_metrics` BigQuery table.

> **Security note:** `scripts/setup_gcp.ps1` includes `roles/run.admin` and `roles/iam.serviceAccountUser` on the default compute SA only because Cloud Build uses it to deploy. For stricter separation in production, move deploy roles onto a dedicated Cloud Build service account.

### 2. Create the Gateway API Key Secret
```powershell
$key = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})
$key | gcloud secrets create gateway-api-key --data-file=-
Write-Host "Save this API key for Streamlit & benchmarks: $key"
```

### 3. Deploy via Cloud Build
```powershell
gcloud builds submit --config=cloudbuild.yaml .
```
Deploys:
- **`mcp-server`** — private (`--no-allow-unauthenticated`) Streamable HTTP `FastMCP` reading BigQuery.
- **`gateway-api`** — public API gated by `GATEWAY_API_KEY`, calling Vertex AI via ADC, minting IAM OIDC ID tokens for `mcp-server`, and writing metrics to BigQuery.

### 4. Verify Live Endpoint
```powershell
$GW_URL = gcloud run services describe gateway-api --region=us-central1 --format="value(status.url)"
$API_KEY = gcloud secrets versions access latest --secret=gateway-api-key

curl.exe "$GW_URL/readyz"
```

### 5. Teardown (Keep Cost Near \$0)
```powershell
gcloud run services delete mcp-server --region=us-central1 --quiet
gcloud run services delete gateway-api --region=us-central1 --quiet
```

*(Optional GPU upgrade: `inference/Dockerfile.vllm` is ready to deploy on Cloud Run L4 GPU once GPU quota is granted—simply point `VLLM_BASE_URL` at that service.)*

---

## Running Tests & Quality Gates Locally
```powershell
uv run --no-sync ruff check src tests inference benchmarks ui
uv run --no-sync ruff format --check src tests inference benchmarks ui
uv run --no-sync mypy
uv run --no-sync pytest --cov=src --cov-fail-under=70 -v
uv run --no-sync python benchmarks/eval_gate.py --dry-run
```

## Troubleshooting
- **`python.exe` blocked on Windows:** Always prefix with `uv run --no-sync python ...`.
- **`pytz` import error in DuckDB:** Already avoided in `ops_tools.py` via `CAST(timestamp AS VARCHAR)`.
- **403 calling `mcp-server` on Cloud Run:** Ensure `USE_VERTEX_ADC=true` and `MCP_SERVER_URL` uses `https://` so `gateway-api` mints OIDC ID tokens automatically.
- **401 calling `gateway-api`:** Verify the `Authorization: Bearer <key>` header matches the `gateway-api-key` secret value (strip trailing newline if pasted).
