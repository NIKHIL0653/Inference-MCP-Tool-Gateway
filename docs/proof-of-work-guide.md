# Proof-of-Work Guide: Capturing Real-Time Results, Images & Logs

This guide walks you through capturing crisp, verifiable artifacts for `README.md` and interviews—**using real outputs from this repo**.

Save all captured assets under `assets/` (create the folder when capturing):
```powershell
New-Item -ItemType Directory -Force assets | Out-Null
```

---

## 1. Architecture Diagram (`assets/architecture.png`)
- Open the Mermaid diagram in [docs/architecture.md](architecture.md) (in GitHub preview, VS Code Mermaid preview, or https://mermaid.live).
- Export as PNG at 2x resolution and save to `assets/architecture.png`.

---

## 2. Live Benchmark JSON & Table (`benchmarks/results_*.json`)

### Local `mock_vllm` Smoke Benchmark (Zero Cost)
```powershell
uv run --no-sync python benchmarks/run_bench.py `
  --base-url http://localhost:8000 `
  --api-key dev-local-key `
  --concurrency 5 `
  --requests 20 `
  --output benchmarks/results_mock_c5.json
```

### Live GCP Vertex AI Benchmark
```powershell
$GW_URL = gcloud run services describe gateway-api --region=us-central1 --format="value(status.url)"
$API_KEY = gcloud secrets versions access latest --secret=gateway-api-key

uv run --no-sync python benchmarks/run_bench.py `
  --base-url $GW_URL `
  --api-key $API_KEY `
  --concurrency 5 `
  --requests 20 `
  --output benchmarks/results_vertex_c5.json
```
The script prints a clean JSON summary (`ttft_p50_ms`, `ttft_p95_ms`, `latency_p50_ms`, `latency_p95_ms`, `throughput_tok_per_s`, `error_rate_pct`). Paste those **exact measured numbers** into the benchmark table in `README.md` and commit the raw JSON file.

---

## 3. Structured JSON Logs & Fallback Proof (Terminal Capture)

Capture the **senior-engineer "break it on purpose" moment** showing the circuit breaker trip and automatic fallback:

### Trigger Normal Request (Happy Path)
```powershell
curl.exe -s -X POST http://localhost:8000/v1/chat/completions `
  -H "Authorization: Bearer dev-local-key" `
  -H "Content-Type: application/json" `
  -H "X-Request-ID: demo-happy-01" `
  -d '{"messages":[{"role":"user","content":"Explain prefix caching briefly."}],"max_tokens":64}'
```

### Trip Circuit Breaker on `mock_vllm` (Simulated 503 Outage)
```powershell
curl.exe -s -X POST http://localhost:8001/admin/chaos `
  -H "Content-Type: application/json" `
  -d '{"fail_mode":true,"ttft_delay_ms":0}'

# Send request -> triggers primary 503 -> fallback -> opens circuit
curl.exe -s -X POST http://localhost:8000/v1/chat/completions `
  -H "Authorization: Bearer dev-local-key" `
  -H "Content-Type: application/json" `
  -H "X-Request-ID: demo-fallback-01" `
  -d '{"messages":[{"role":"user","content":"Still alive?"}],"max_tokens":64}'

# Restore mock_vllm
curl.exe -s -X POST http://localhost:8001/admin/chaos `
  -H "Content-Type: application/json" `
  -d '{"fail_mode":false,"ttft_delay_ms":25}'
```
Screenshot or copy the structured JSON log lines from Terminal 3 showing `request_id`, `error_code`, `fallback_reason="primary_backend_unavailable"`, and `circuit_state="open"`!

---

## 4. Streamlit Dashboard Screenshot (`assets/dashboard.png`)
1. Launch the dashboard (`uv run --no-sync streamlit run ui/app.py` → `http://localhost:8501`).
2. Point **Gateway Base URL** at `http://localhost:8000` (local) or your `$GW_URL` (Cloud Run) and enter the API key.
3. Send **8–12 prompts** (mix `low` and `high` complexity hints so multiple backends/latencies appear on the Altair chart).
4. Take a full-width screenshot showing:
   - Live metrics panel (`Primary Backend`, `Circuit State`, `Requests`, `Avg Latency`, `Est. Cost`)
   - Prompt response badge (`Backend`, `Model`, `Latency`, `Cost`)
   - Session Latency & TTFT Altair line chart
5. Save as `assets/dashboard.png`.

---

## 5. BigQuery & Cloud Run Proof (GCP Screenshots)
1. **BigQuery rows (`assets/bigquery.png`):**
   - Run in GCP Console BigQuery Studio (or CLI):
     ```sql
     SELECT request_id, timestamp, backend, model, route_reason, fallback_reason,
            status, ttft_ms, latency_ms, estimated_cost_usd
     FROM `project-f7dbacd9-8e41-418c-8f2.infer_mcp_gateway.inference_metrics`
     ORDER BY timestamp DESC
     LIMIT 20;
     ```
2. **Cloud Run Logs (`assets/cloud-run-logs.png`):**
   - In Cloud Logging, filter `resource.type="cloud_run_revision" AND resource.labels.service_name="gateway-api"` to show structured JSON entries with `request_id` and `latency_ms`.
3. **CI Badge / Green Test Run (`assets/ci-pass.png`):**
   - Screenshot the passing GitHub Actions run (`ruff`, `mypy`, `pytest --cov`, `eval_gate.py --dry-run`).

---

## 6. 45–60s Demo GIF (`assets/demo.gif`)
Record your screen using **ScreenToGif** (Windows) or **OBS**:
1. **0–10s:** Show `assets/architecture.png` or the Gateway `/readyz` response.
2. **10–30s:** Send a prompt in Streamlit → show live response badge + Altair chart update.
3. **30–45s:** Toggle `/admin/chaos` (`fail_mode: true`) → send another prompt → show `CIRCUIT STATE: OPEN` and automatic fallback log.
4. **45–55s:** Flash the BigQuery / `run_bench.py` JSON summary.

Export at 10–12 FPS, width `1200px`, keep under `10 MB`, and save to `assets/demo.gif`.

*(Optional backup: record a 90s Loom/unlisted YouTube walkthrough so reviewers can always inspect the live flow even when Cloud Run services are scaled to zero.)*
