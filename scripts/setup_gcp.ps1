# One-time GCP bootstrap for infer-mcp-gateway (Vertex AI + Cloud Run + BigQuery).
$ErrorActionPreference = "Stop"

$PROJECT_ID = "project-f7dbacd9-8e41-418c-8f2"
$REGION = "us-central1"
$REPO = "infer-mcp-gateway"
$DATASET = "infer_mcp_gateway"

Write-Host "Setting active project to $PROJECT_ID..."
gcloud config set project $PROJECT_ID

Write-Host "Enabling required GCP APIs..."
gcloud services enable `
    run.googleapis.com `
    cloudbuild.googleapis.com `
    artifactregistry.googleapis.com `
    bigquery.googleapis.com `
    secretmanager.googleapis.com `
    aiplatform.googleapis.com

Write-Host "Granting Vertex AI, BigQuery, and Secret Manager IAM roles to Cloud Run runtime SA..."
$PROJECT_NUMBER = gcloud projects describe $PROJECT_ID --format="value(projectNumber)"
$RUNTIME_SA = "${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

# Note: Runtime services only need aiplatform.user, bigquery.dataEditor, bigquery.jobUser,
# and secretmanager.secretAccessor. run.admin + iam.serviceAccountUser are included below
# only because the default compute SA also executes Cloud Build deployments in this setup.
foreach ($ROLE in @(
    "roles/aiplatform.user",
    "roles/bigquery.dataEditor",
    "roles/bigquery.jobUser",
    "roles/secretmanager.secretAccessor",
    "roles/run.admin",
    "roles/iam.serviceAccountUser"
)) {
    gcloud projects add-iam-policy-binding $PROJECT_ID `
        --member="serviceAccount:${RUNTIME_SA}" `
        --role=$ROLE `
        --quiet | Out-Null
}

Write-Host "Creating Artifact Registry repository ($REPO)..."
gcloud artifacts repositories create $REPO `
    --repository-format=docker `
    --location=$REGION `
    --description="infer-mcp-gateway container images"

Write-Host "Creating BigQuery dataset and inference_metrics table..."
bq --location=$REGION mk -d --description="Inference metrics and audit ledger" "${PROJECT_ID}:${DATASET}"
bq mk --table "${PROJECT_ID}:${DATASET}.inference_metrics" `
    request_id:STRING,caller_id:STRING,timestamp:TIMESTAMP,backend:STRING,model:STRING,route_reason:STRING,fallback_reason:STRING,status:STRING,prompt_tokens:INTEGER,completion_tokens:INTEGER,ttft_ms:FLOAT,latency_ms:FLOAT,estimated_cost_usd:FLOAT,savings_usd:FLOAT,cache_hit:BOOLEAN,error_code:STRING

Write-Host "Done! Next: create 'gateway-api-key' secret and run: gcloud builds submit --config=cloudbuild.yaml ."
