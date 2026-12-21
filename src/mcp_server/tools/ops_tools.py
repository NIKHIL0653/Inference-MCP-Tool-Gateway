"""Read-only enterprise operational tools backing the FastMCP server."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import duckdb

from gateway.config import Settings
from gateway.domain.cost import CostCalculator
from gateway.domain.models import BackendName, TokenUsage
from gateway.domain.router import RouterPolicy
from gateway.infra.logging import get_logger
from mcp_server.schemas import (
    BackendHealthEntry,
    ErrorRecord,
    EstimateCostInput,
    EstimateCostResult,
    ModelHealthResult,
    QueryMetricsInput,
    QueryMetricsResult,
    RoutingRulesResult,
    SearchErrorsInput,
    SearchErrorsResult,
)

logger = get_logger(__name__)


class MetricsReader(Protocol):
    """Read-only interface for querying the inference metrics ledger."""

    async def summarize(
        self, *, window_minutes: int, backend: str | None
    ) -> QueryMetricsResult: ...

    async def recent_errors(self, *, limit: int, error_code: str | None) -> SearchErrorsResult: ...


class DuckDBMetricsReader:
    """Async wrapper around read-only DuckDB queries."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)

    async def summarize(self, *, window_minutes: int, backend: str | None) -> QueryMetricsResult:
        return await asyncio.to_thread(self._summarize_sync, window_minutes, backend)

    async def recent_errors(self, *, limit: int, error_code: str | None) -> SearchErrorsResult:
        return await asyncio.to_thread(self._recent_errors_sync, limit, error_code)

    def _summarize_sync(self, window_minutes: int, backend: str | None) -> QueryMetricsResult:
        if not self._db_path.exists():
            return QueryMetricsResult(
                window_minutes=window_minutes,
                backend_filter=backend,
                request_count=0,
                error_count=0,
                fallback_count=0,
                avg_ttft_ms=None,
                p95_latency_ms=None,
                total_cost_usd=0.0,
                total_savings_usd=0.0,
                source="duckdb:empty",
            )

        cutoff = datetime.now(UTC) - timedelta(minutes=window_minutes)
        params: list[object] = [cutoff]
        where_clauses = ["timestamp >= ?"]
        if backend:
            where_clauses.append("backend = ?")
            params.append(backend)

        query = f"""
            SELECT
                COUNT(*)::INT AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END)::INT AS error_count,
                SUM(CASE WHEN fallback_reason IS NOT NULL THEN 1 ELSE 0 END)::INT AS fallback_count,
                AVG(ttft_ms) AS avg_ttft_ms,
                QUANTILE_CONT(latency_ms, 0.95) AS p95_latency_ms,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(SUM(savings_usd), 0.0) AS total_savings_usd
            FROM inference_metrics
            WHERE {" AND ".join(where_clauses)}
        """

        with duckdb.connect(str(self._db_path), read_only=True) as conn:
            row = conn.execute(query, params).fetchone()

        if row is None or row[0] == 0:
            return QueryMetricsResult(
                window_minutes=window_minutes,
                backend_filter=backend,
                request_count=0,
                error_count=0,
                fallback_count=0,
                avg_ttft_ms=None,
                p95_latency_ms=None,
                total_cost_usd=0.0,
                total_savings_usd=0.0,
                source="duckdb",
            )

        return QueryMetricsResult(
            window_minutes=window_minutes,
            backend_filter=backend,
            request_count=int(row[0]),
            error_count=int(row[1] or 0),
            fallback_count=int(row[2] or 0),
            avg_ttft_ms=round(float(row[3]), 2) if row[3] is not None else None,
            p95_latency_ms=round(float(row[4]), 2) if row[4] is not None else None,
            total_cost_usd=round(float(row[5]), 8),
            total_savings_usd=round(float(row[6]), 8),
            source="duckdb",
        )

    def _recent_errors_sync(self, limit: int, error_code: str | None) -> SearchErrorsResult:
        if not self._db_path.exists():
            return SearchErrorsResult(
                count=0,
                error_code_filter=error_code,
                errors=[],
                source="duckdb:empty",
            )

        params: list[object] = []
        where_clauses = ["status = 'error'"]
        if error_code:
            where_clauses.append("error_code = ?")
            params.append(error_code)
        params.append(limit)

        query = f"""
            SELECT
                request_id,
                CAST(timestamp AS VARCHAR),
                backend,
                model,
                error_code,
                fallback_reason,
                latency_ms
            FROM inference_metrics
            WHERE {" AND ".join(where_clauses)}
            ORDER BY timestamp DESC
            LIMIT ?
        """

        with duckdb.connect(str(self._db_path), read_only=True) as conn:
            rows = conn.execute(query, params).fetchall()

        records = [
            ErrorRecord(
                request_id=str(r[0]),
                timestamp=r[1] if isinstance(r[1], datetime) else datetime.fromisoformat(str(r[1])),
                backend=str(r[2]),
                model=str(r[3]),
                error_code=str(r[4]) if r[4] is not None else None,
                fallback_reason=str(r[5]) if r[5] is not None else None,
                latency_ms=round(float(r[6]), 2),
            )
            for r in rows
        ]
        return SearchErrorsResult(
            count=len(records),
            error_code_filter=error_code,
            errors=records,
            source="duckdb",
        )


class BigQueryMetricsReader:
    """Read-only async wrapper around GCP BigQuery inference metrics queries."""

    def __init__(
        self,
        *,
        project_id: str,
        dataset: str,
        table: str = "inference_metrics",
        client: Any = None,  # Any: optional google.cloud.bigquery.Client
    ) -> None:
        self._project_id = project_id
        self._table_ref = f"{project_id}.{dataset}.{table}"
        self._client = client

    def _get_client(self) -> Any:  # Any: optional google.cloud.bigquery.Client
        if self._client is None:
            from google.cloud import bigquery

            self._client = bigquery.Client(project=self._project_id)
        return self._client

    async def summarize(self, *, window_minutes: int, backend: str | None) -> QueryMetricsResult:
        return await asyncio.to_thread(self._summarize_sync, window_minutes, backend)

    async def recent_errors(self, *, limit: int, error_code: str | None) -> SearchErrorsResult:
        return await asyncio.to_thread(self._recent_errors_sync, limit, error_code)

    def _summarize_sync(self, window_minutes: int, backend: str | None) -> QueryMetricsResult:
        from google.cloud import bigquery

        cutoff = datetime.now(UTC) - timedelta(minutes=window_minutes)
        clauses = ["timestamp >= @cutoff"]
        params = [bigquery.ScalarQueryParameter("cutoff", "TIMESTAMP", cutoff)]
        if backend:
            clauses.append("backend = @backend")
            params.append(bigquery.ScalarQueryParameter("backend", "STRING", backend))

        query = f"""
            SELECT
                COUNT(*) AS request_count,
                COUNTIF(status = 'error') AS error_count,
                COUNTIF(fallback_reason IS NOT NULL) AS fallback_count,
                AVG(ttft_ms) AS avg_ttft_ms,
                APPROX_QUANTILES(latency_ms, 100)[OFFSET(95)] AS p95_latency_ms,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(SUM(savings_usd), 0.0) AS total_savings_usd
            FROM `{self._table_ref}`
            WHERE {" AND ".join(clauses)}
        """
        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = list(self._get_client().query(query, job_config=job_config).result())
        if not rows or int(rows[0]["request_count"]) == 0:
            return QueryMetricsResult(
                window_minutes=window_minutes,
                backend_filter=backend,
                request_count=0,
                error_count=0,
                fallback_count=0,
                avg_ttft_ms=None,
                p95_latency_ms=None,
                total_cost_usd=0.0,
                total_savings_usd=0.0,
                source="bigquery",
            )

        r = rows[0]
        return QueryMetricsResult(
            window_minutes=window_minutes,
            backend_filter=backend,
            request_count=int(r["request_count"]),
            error_count=int(r["error_count"]),
            fallback_count=int(r["fallback_count"]),
            avg_ttft_ms=round(float(r["avg_ttft_ms"]), 2) if r["avg_ttft_ms"] is not None else None,
            p95_latency_ms=round(float(r["p95_latency_ms"]), 2)
            if r["p95_latency_ms"] is not None
            else None,
            total_cost_usd=round(float(r["total_cost_usd"]), 8),
            total_savings_usd=round(float(r["total_savings_usd"]), 8),
            source="bigquery",
        )

    def _recent_errors_sync(self, limit: int, error_code: str | None) -> SearchErrorsResult:
        from google.cloud import bigquery

        clauses = ["status = 'error'"]
        params = [bigquery.ScalarQueryParameter("limit", "INT64", limit)]
        if error_code:
            clauses.append("error_code = @error_code")
            params.append(bigquery.ScalarQueryParameter("error_code", "STRING", error_code))

        query = f"""
            SELECT request_id, timestamp, backend, model, error_code, fallback_reason, latency_ms
            FROM `{self._table_ref}`
            WHERE {" AND ".join(clauses)}
            ORDER BY timestamp DESC
            LIMIT @limit
        """
        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = list(self._get_client().query(query, job_config=job_config).result())
        records = [
            ErrorRecord(
                request_id=str(r["request_id"]),
                timestamp=r["timestamp"]
                if isinstance(r["timestamp"], datetime)
                else datetime.fromisoformat(str(r["timestamp"])),
                backend=str(r["backend"]),
                model=str(r["model"]),
                error_code=str(r["error_code"]) if r["error_code"] is not None else None,
                fallback_reason=str(r["fallback_reason"])
                if r["fallback_reason"] is not None
                else None,
                latency_ms=round(float(r["latency_ms"]), 2),
            )
            for r in rows
        ]
        return SearchErrorsResult(
            count=len(records),
            error_code_filter=error_code,
            errors=records,
            source="bigquery",
        )


def _default_metrics_reader(settings: Settings) -> MetricsReader:
    if settings.metrics_backend == "bigquery" and settings.gcp_project_id:
        return BigQueryMetricsReader(
            project_id=settings.gcp_project_id,
            dataset=settings.bigquery_dataset,
        )
    return DuckDBMetricsReader(settings.duckdb_path)


class OpsToolService:
    """Business logic behind all read-only operational MCP tools."""

    def __init__(
        self,
        settings: Settings,
        *,
        metrics_reader: MetricsReader | None = None,
        cost_calculator: CostCalculator | None = None,
    ) -> None:
        self._settings = settings
        self._metrics_reader: MetricsReader = metrics_reader or _default_metrics_reader(settings)
        self._cost_calculator = cost_calculator or CostCalculator(
            baseline_model=settings.fallback_model
        )
        self._router = RouterPolicy(
            primary_backend=BackendName(settings.inference_backend),
            primary_model=settings.vllm_model,
            fallback_model=settings.fallback_model,
            complex_token_threshold=settings.router_complex_token_threshold,
        )

    def get_model_health(self) -> ModelHealthResult:
        primary = self._settings.inference_backend
        primary_status = "mock_mode" if primary == "mock" else "configured"
        fallback_has_key = bool(self._settings.fallback_api_key.get_secret_value())
        fallback_status = "configured" if fallback_has_key else "missing_credentials"

        backends = [
            BackendHealthEntry(
                backend=primary,
                model=self._settings.vllm_model,
                endpoint=self._settings.vllm_base_url,
                configured=True,
                status=primary_status,  # type: ignore[arg-type]
            ),
            BackendHealthEntry(
                backend=self._settings.fallback_provider,
                model=self._settings.fallback_model,
                endpoint=self._settings.fallback_base_url,
                configured=fallback_has_key,
                status=fallback_status,  # type: ignore[arg-type]
            ),
        ]
        logger.info("mcp_tool_get_model_health", active_primary=primary)
        return ModelHealthResult(
            app_env=self._settings.app_env,
            active_primary_backend=primary,
            backends=backends,
        )

    async def query_inference_metrics(self, params: QueryMetricsInput) -> QueryMetricsResult:
        logger.info(
            "mcp_tool_query_inference_metrics",
            window_minutes=params.window_minutes,
            backend=params.backend,
        )
        return await self._metrics_reader.summarize(
            window_minutes=params.window_minutes,
            backend=params.backend,
        )

    def estimate_request_cost(self, params: EstimateCostInput) -> EstimateCostResult:
        usage = TokenUsage(
            prompt_tokens=params.prompt_tokens,
            completion_tokens=params.completion_tokens,
        )
        cost = self._cost_calculator.estimate_cost_usd(params.model, usage)
        savings = self._cost_calculator.estimate_savings_usd(params.model, usage)
        logger.info(
            "mcp_tool_estimate_request_cost",
            model=params.model,
            estimated_cost_usd=cost,
        )
        return EstimateCostResult(
            model=params.model,
            prompt_tokens=params.prompt_tokens,
            completion_tokens=params.completion_tokens,
            estimated_cost_usd=cost,
            estimated_savings_vs_baseline_usd=savings,
            baseline_model=self._settings.fallback_model,
        )

    async def search_recent_errors(self, params: SearchErrorsInput) -> SearchErrorsResult:
        logger.info(
            "mcp_tool_search_recent_errors",
            limit=params.limit,
            error_code=params.error_code,
        )
        return await self._metrics_reader.recent_errors(
            limit=params.limit,
            error_code=params.error_code,
        )

    def list_routing_rules(self) -> RoutingRulesResult:
        rules = self._router.rules
        logger.info("mcp_tool_list_routing_rules")
        return RoutingRulesResult(
            primary_backend=str(rules["primary_backend"]),
            primary_model=str(rules["primary_model"]),
            fallback_model=str(rules["fallback_model"]),
            complex_token_threshold=int(rules["complex_token_threshold"]),
            tight_latency_sla_ms=int(rules["tight_latency_sla_ms"]),
            max_output_tokens=self._settings.router_max_output_tokens,
            max_tool_calls=self._settings.router_max_tool_calls,
            allowed_tools=sorted(self._settings.allowed_tool_names),
        )
