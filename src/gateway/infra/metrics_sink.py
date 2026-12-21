"""MetricsSink implementations: InMemory, JSONL, DuckDB (dev), and BigQuery (GCP)."""

import asyncio
import json
from pathlib import Path
from threading import Lock
from typing import Any

import duckdb

from gateway.config import Settings
from gateway.domain.models import InferenceMetric
from gateway.domain.ports import MetricsSink
from gateway.infra.logging import get_logger

logger = get_logger(__name__)

_DUCKDB_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS inference_metrics (
    request_id VARCHAR,
    caller_id VARCHAR,
    timestamp TIMESTAMPTZ,
    backend VARCHAR,
    model VARCHAR,
    route_reason VARCHAR,
    fallback_reason VARCHAR,
    status VARCHAR,
    prompt_tokens INT,
    completion_tokens INT,
    ttft_ms DOUBLE,
    latency_ms DOUBLE,
    estimated_cost_usd DOUBLE,
    savings_usd DOUBLE,
    cache_hit BOOLEAN,
    error_code VARCHAR
)
"""


def _summarize_metrics(items: list[InferenceMetric]) -> dict[str, float | int]:
    count = len(items)
    if count == 0:
        return {
            "request_count": 0,
            "error_count": 0,
            "fallback_count": 0,
            "avg_latency_ms": 0.0,
            "avg_ttft_ms": 0.0,
            "total_cost_usd": 0.0,
            "total_savings_usd": 0.0,
        }

    error_count = sum(1 for m in items if m.status == "error")
    fallback_count = sum(1 for m in items if m.fallback_reason is not None)
    ttft_vals = [m.ttft_ms for m in items if m.ttft_ms is not None]
    avg_ttft = round(sum(ttft_vals) / len(ttft_vals), 2) if ttft_vals else 0.0
    avg_latency = round(sum(m.latency_ms for m in items) / count, 2)
    total_cost = round(sum(m.estimated_cost_usd for m in items), 8)
    total_savings = round(sum(m.savings_usd for m in items), 8)
    return {
        "request_count": count,
        "error_count": error_count,
        "fallback_count": fallback_count,
        "avg_latency_ms": avg_latency,
        "avg_ttft_ms": avg_ttft,
        "total_cost_usd": total_cost,
        "total_savings_usd": total_savings,
    }


class InMemoryMetricsSink:
    """Thread-safe bounded in-memory metrics ledger for fast tests and local runs."""

    def __init__(self, *, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._lock = Lock()
        self._entries: list[InferenceMetric] = []

    async def record(self, metric: InferenceMetric) -> None:
        with self._lock:
            self._entries.append(metric)
            if len(self._entries) > self._max_entries:
                self._entries = self._entries[-self._max_entries :]

    async def summarize(self, *, caller_id: str | None = None) -> dict[str, float | int]:
        with self._lock:
            items = (
                [m for m in self._entries if m.caller_id == caller_id]
                if caller_id is not None
                else list(self._entries)
            )
        return _summarize_metrics(items)


class JSONLMetricsSink:
    """Append-only JSONL file ledger with blocking I/O offloaded via asyncio.to_thread."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = Lock()

    async def record(self, metric: InferenceMetric) -> None:
        await asyncio.to_thread(self._record_sync, metric)

    async def summarize(self, *, caller_id: str | None = None) -> dict[str, float | int]:
        return await asyncio.to_thread(self._summarize_sync, caller_id)

    def _record_sync(self, metric: InferenceMetric) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        line = metric.model_dump_json() + "\n"
        with self._lock, self._path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def _summarize_sync(self, caller_id: str | None) -> dict[str, float | int]:
        if not self._path.exists():
            return _summarize_metrics([])
        items: list[InferenceMetric] = []
        with self._lock, self._path.open("r", encoding="utf-8") as handle:
            for raw in handle:
                raw = raw.strip()
                if not raw:
                    continue
                metric = InferenceMetric.model_validate(json.loads(raw))
                if caller_id is None or metric.caller_id == caller_id:
                    items.append(metric)
        return _summarize_metrics(items)


class DuckDBMetricsSink:
    """Local DuckDB metrics ledger with all blocking calls wrapped in asyncio.to_thread."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._lock = Lock()

    async def record(self, metric: InferenceMetric) -> None:
        await asyncio.to_thread(self._record_sync, metric)

    async def summarize(self, *, caller_id: str | None = None) -> dict[str, float | int]:
        return await asyncio.to_thread(self._summarize_sync, caller_id)

    def _ensure_schema(self, conn: duckdb.DuckDBPyConnection) -> None:
        conn.execute(_DUCKDB_CREATE_TABLE_SQL)

    def _record_sync(self, metric: InferenceMetric) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, duckdb.connect(str(self._db_path)) as conn:
            self._ensure_schema(conn)
            conn.execute(
                """
                INSERT INTO inference_metrics VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                [
                    metric.request_id,
                    metric.caller_id,
                    metric.timestamp,
                    metric.backend.value,
                    metric.model,
                    metric.route_reason,
                    metric.fallback_reason,
                    metric.status,
                    metric.prompt_tokens,
                    metric.completion_tokens,
                    metric.ttft_ms,
                    metric.latency_ms,
                    metric.estimated_cost_usd,
                    metric.savings_usd,
                    metric.cache_hit,
                    metric.error_code,
                ],
            )

    def _summarize_sync(self, caller_id: str | None) -> dict[str, float | int]:
        if not self._db_path.exists():
            return _summarize_metrics([])

        params: list[object] = []
        where = ""
        if caller_id is not None:
            where = "WHERE caller_id = ?"
            params.append(caller_id)

        query = f"""
            SELECT
                COUNT(*)::INT,
                COALESCE(SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0)::INT,
                COALESCE(SUM(CASE WHEN fallback_reason IS NOT NULL THEN 1 ELSE 0 END), 0)::INT,
                COALESCE(AVG(latency_ms), 0.0),
                COALESCE(AVG(ttft_ms), 0.0),
                COALESCE(SUM(estimated_cost_usd), 0.0),
                COALESCE(SUM(savings_usd), 0.0)
            FROM inference_metrics
            {where}
        """

        with self._lock, duckdb.connect(str(self._db_path), read_only=True) as conn:
            row = conn.execute(query, params).fetchone()

        if row is None or int(row[0]) == 0:
            return _summarize_metrics([])

        return {
            "request_count": int(row[0]),
            "error_count": int(row[1]),
            "fallback_count": int(row[2]),
            "avg_latency_ms": round(float(row[3]), 2),
            "avg_ttft_ms": round(float(row[4]), 2),
            "total_cost_usd": round(float(row[5]), 8),
            "total_savings_usd": round(float(row[6]), 8),
        }


class BigQueryMetricsSink:
    """GCP BigQuery streaming ledger sink (requires optional `gcp` extra)."""

    def __init__(
        self,
        *,
        project_id: str,
        dataset: str,
        table: str = "inference_metrics",
        client: Any = None,  # Any: optional google.cloud.bigquery.Client
    ) -> None:
        if not project_id:
            raise ValueError("GCP_PROJECT_ID is required for BigQueryMetricsSink")
        self._project_id = project_id
        self._dataset = dataset
        self._table = table
        self._table_ref = f"{project_id}.{dataset}.{table}"
        self._client = client

    def _get_client(self) -> Any:  # Any: optional google.cloud.bigquery.Client
        if self._client is None:
            from google.cloud import bigquery

            self._client = bigquery.Client(project=self._project_id)
        return self._client

    async def record(self, metric: InferenceMetric) -> None:
        await asyncio.to_thread(self._record_sync, metric)

    async def summarize(self, *, caller_id: str | None = None) -> dict[str, float | int]:
        return await asyncio.to_thread(self._summarize_sync, caller_id)

    def _record_sync(self, metric: InferenceMetric) -> None:
        row = {
            "request_id": metric.request_id,
            "caller_id": metric.caller_id,
            "timestamp": metric.timestamp.isoformat(),
            "backend": metric.backend.value,
            "model": metric.model,
            "route_reason": metric.route_reason,
            "fallback_reason": metric.fallback_reason,
            "status": metric.status,
            "prompt_tokens": metric.prompt_tokens,
            "completion_tokens": metric.completion_tokens,
            "ttft_ms": metric.ttft_ms,
            "latency_ms": metric.latency_ms,
            "estimated_cost_usd": metric.estimated_cost_usd,
            "savings_usd": metric.savings_usd,
            "cache_hit": metric.cache_hit,
            "error_code": metric.error_code,
        }
        client = self._get_client()
        errors = client.insert_rows_json(self._table_ref, [row])
        if errors:
            logger.error("bigquery_insert_failed", table=self._table_ref, errors=errors)
            raise RuntimeError(f"BigQuery insert failed: {errors}")

    def _summarize_sync(self, caller_id: str | None) -> dict[str, float | int]:
        from google.cloud import bigquery

        where = "WHERE caller_id = @caller_id" if caller_id is not None else ""
        query = f"""
            SELECT
                COUNT(*) AS request_count,
                COUNTIF(status = 'error') AS error_count,
                COUNTIF(fallback_reason IS NOT NULL) AS fallback_count,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                COALESCE(AVG(ttft_ms), 0.0) AS avg_ttft_ms,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(SUM(savings_usd), 0.0) AS total_savings_usd
            FROM `{self._table_ref}`
            {where}
        """
        job_config = (
            bigquery.QueryJobConfig(
                query_parameters=[bigquery.ScalarQueryParameter("caller_id", "STRING", caller_id)]
            )
            if caller_id is not None
            else None
        )
        client = self._get_client()
        rows = list(client.query(query, job_config=job_config).result())
        if not rows or int(rows[0]["request_count"]) == 0:
            return _summarize_metrics([])

        r = rows[0]
        return {
            "request_count": int(r["request_count"]),
            "error_count": int(r["error_count"]),
            "fallback_count": int(r["fallback_count"]),
            "avg_latency_ms": round(float(r["avg_latency_ms"]), 2),
            "avg_ttft_ms": round(float(r["avg_ttft_ms"]), 2),
            "total_cost_usd": round(float(r["total_cost_usd"]), 8),
            "total_savings_usd": round(float(r["total_savings_usd"]), 8),
        }


def build_metrics_sink(settings: Settings) -> MetricsSink:
    """Factory creating the configured MetricsSink backend."""
    if settings.metrics_backend == "bigquery":
        return BigQueryMetricsSink(
            project_id=settings.gcp_project_id,
            dataset=settings.bigquery_dataset,
        )
    if settings.metrics_backend == "jsonl":
        return JSONLMetricsSink(Path(settings.duckdb_path).with_suffix(".jsonl"))
    return DuckDBMetricsSink(settings.duckdb_path)
