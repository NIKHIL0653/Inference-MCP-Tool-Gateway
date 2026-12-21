"""Unit tests for JSONL, DuckDB, and BigQuery metrics sinks plus telemetry helpers."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from gateway.config import Settings
from gateway.domain import BackendName, InferenceMetric
from gateway.infra.metrics_sink import (
    BigQueryMetricsSink,
    DuckDBMetricsSink,
    JSONLMetricsSink,
    build_metrics_sink,
)
from gateway.infra.telemetry import LangfuseTracker, configure_telemetry, start_span
from gateway.infra.vllm_client import VLLMClient


def _metric(request_id: str, caller_id: str = "key:abc", status: str = "ok") -> InferenceMetric:
    return InferenceMetric(
        request_id=request_id,
        caller_id=caller_id,
        backend=BackendName.VLLM,
        model="Qwen/Qwen2.5-7B-Instruct",
        route_reason="primary_cost_optimized",
        status=status,  # type: ignore[arg-type]
        prompt_tokens=100,
        completion_tokens=50,
        ttft_ms=120.0,
        latency_ms=400.0,
        estimated_cost_usd=0.001,
        savings_usd=0.002,
    )


async def test_jsonl_metrics_sink_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "metrics.jsonl"
    sink = JSONLMetricsSink(path)

    empty = await sink.summarize()
    assert empty["request_count"] == 0

    await sink.record(_metric("r1", caller_id="key:a"))
    await sink.record(_metric("r2", caller_id="key:b", status="error"))

    total = await sink.summarize()
    assert total["request_count"] == 2
    assert total["error_count"] == 1

    scoped = await sink.summarize(caller_id="key:a")
    assert scoped["request_count"] == 1
    assert scoped["error_count"] == 0


async def test_duckdb_metrics_sink_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "metrics.duckdb"
    sink = DuckDBMetricsSink(db_path)

    empty = await sink.summarize()
    assert empty["request_count"] == 0

    await sink.record(_metric("r1", caller_id="key:a"))
    await sink.record(_metric("r2", caller_id="key:b", status="error"))

    total = await sink.summarize()
    assert total["request_count"] == 2
    assert total["error_count"] == 1

    scoped = await sink.summarize(caller_id="key:a")
    assert scoped["request_count"] == 1
    assert scoped["avg_ttft_ms"] == 120.0


async def test_bigquery_metrics_sink_with_fake_client() -> None:
    with pytest.raises(ValueError, match="GCP_PROJECT_ID"):
        BigQueryMetricsSink(project_id="", dataset="ds")

    fake_client = MagicMock()
    fake_client.insert_rows_json.return_value = []
    sink = BigQueryMetricsSink(project_id="proj-1", dataset="ds", client=fake_client)

    await sink.record(_metric("r1"))
    fake_client.insert_rows_json.assert_called_once()

    fake_client.insert_rows_json.return_value = [{"error": "bad row"}]
    with pytest.raises(RuntimeError, match="BigQuery insert failed"):
        await sink.record(_metric("r2"))


def test_build_metrics_sink_selects_backend(tmp_path: Path) -> None:
    assert isinstance(
        build_metrics_sink(Settings(metrics_backend="duckdb", duckdb_path=str(tmp_path / "a.db"))),
        DuckDBMetricsSink,
    )
    assert isinstance(
        build_metrics_sink(Settings(metrics_backend="jsonl", duckdb_path=str(tmp_path / "a.db"))),
        JSONLMetricsSink,
    )
    assert isinstance(
        build_metrics_sink(Settings(metrics_backend="bigquery", gcp_project_id="proj-1")),
        BigQueryMetricsSink,
    )


def test_telemetry_helpers_and_noop_langfuse() -> None:
    settings = Settings()
    tracer = configure_telemetry(settings)
    assert tracer is not None
    with start_span("unit_test_span", attributes={"request_id": "req-1", "skip": None}) as span:
        assert span is not None

    tracker = LangfuseTracker(settings)
    assert tracker.enabled is False
    tracker.record_generation(
        request_id="req-1",
        model="Qwen/Qwen2.5-7B-Instruct",
        backend="vllm",
        prompt_tokens=10,
        completion_tokens=5,
        latency_ms=100.0,
    )


async def test_vllm_client_uses_dynamic_auth_token_provider() -> None:
    tokens = iter(["tok-1", "tok-2"])
    client = VLLMClient(
        base_url="https://us-central1-aiplatform.googleapis.com/v1",
        model="google/gemini-2.0-flash-001",
        auth_token_provider=lambda: next(tokens),
    )
    try:
        assert client._headers("r1")["Authorization"] == "Bearer tok-1"
        assert client._headers("r2")["Authorization"] == "Bearer tok-2"
    finally:
        await client.aclose()
