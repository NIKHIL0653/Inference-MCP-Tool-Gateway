# Deployment Guide: `infer-mcp-gateway` on GCP (Vertex AI)

Target project: **`project-f7dbacd9-8e41-418c-8f2`** (`us-central1`, scale-to-zero `--min-instances=0`, **zero GPU quota required**).

*(Note: `inference/Dockerfile.vllm` stays in the repo intact so you can switch `VLLM_BASE_URL` to a self-hosted Cloud Run L4 GPU once GCP unlocks GPU quota.)*

## 1. Authenticate & Run One-Time Bootstrap
From PowerShell in the repo root:
```powershell
gcloud auth login
.\scripts\setup_gcp.ps1
```
This enables `run`, `cloudbuild`, `artifactregistry`, `bigquery`, `secretmanager`, and `aiplatform` (Vertex AI), grants the Cloud Run runtime service account least-privilege IAM roles, creates the Artifact Registry repo, and creates the BigQuery `inference_metrics` table.

## 2. Create the Gateway API Key Secret
```powershell
$key = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})
$key | gcloud secrets create gateway-api-key --data-file=-
Write-Host "Save this API key for Streamlit/benchmarks: $key"
```

## 3. Build & Deploy to Cloud Run
```powershell
gcloud builds submit --config=cloudbuild.yaml .
```
Deploys 2 scale-to-zero CPU services:
- **`mcp-server`** — `FastMCP` over Streamable HTTP reading real metrics from BigQuery.
- **`gateway-api`** — FastAPI gateway calling **Vertex AI `google/gemini-2.0-flash-001`** via IAM/ADC (zero static LLM API keys) and writing itemized metrics to BigQuery.

## 4. Verify Live Endpoint & Capture Proof-of-Work
```powershell
$GW_URL = gcloud run services describe gateway-api --region=us-central1 --format="value(status.url)"
$API_KEY = gcloud secrets versions access latest --secret=gateway-api-key

# Health check
curl.exe "$GW_URL/readyz"

# Run concurrency benchmark (saves raw JSON for README/docs)
uv run --no-sync python benchmarks/run_bench.py `
  --base-url $GW_URL `
  --api-key $API_KEY `
  --concurrency 5 `
  --requests 20 `
  --output benchmarks/results_vertex_c5.json

# Launch Streamlit dashboard pointed at your live Cloud Run URL
uv run --extra ui streamlit run ui/app.py
```

## 5. Proof-of-Work Capture Checklist for README
1. **Benchmark table:** Commit `benchmarks/results_vertex_c5.json` and paste measured `TTFT p50/p95`, `latency p50/p95`, `tok/s`, and error rate.
2. **Demo GIF (`assets/demo.gif`, 45–60s):** Record prompt → live Vertex AI response → dashboard latency chart update → BigQuery rows.
3. **Dashboard screenshot (`assets/dashboard.png`):** After sending 10–15 prompts through Streamlit.
4. **BigQuery proof:** Screenshot rows in `project-f7dbacd9-8e41-418c-8f2.infer_mcp_gateway.inference_metrics`.
5. **Teardown (optional):**
   ```powershell
   gcloud run services delete mcp-server --region=us-central1 --quiet
   gcloud run services delete gateway-api --region=us-central1 --quiet
   ```
