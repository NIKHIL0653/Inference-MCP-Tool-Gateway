"""Unit tests for Vertex ADC token providers, BigQuery reader/sink, and app wiring."""

import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from gateway.app import create_app
from gateway.config import Settings
from gateway.domain import ChatCompletionRequest, ChatMessage, ToolCallPolicy
from gateway.infra.mcp_client import MCPToolClient
from gateway.infra.metrics_sink import BigQueryMetricsSink, DuckDBMetricsSink
from gateway.infra.vertex_auth import (
    create_cloud_run_id_token_provider,
    create_vertex_token_provider,
)
from gateway.infra.vllm_client import VLLMClient
from mcp_server.tools.ops_tools import (
    BigQueryMetricsReader,
    DuckDBMetricsReader,
    _default_metrics_reader,
)


def _install_fake_google_auth(
    *,
    creds: MagicMock | None = None,
    id_token_value: str | None = "oidc-token-123",
) -> dict[str, types.ModuleType]:
    google_mod = types.ModuleType("google")
    auth_mod = types.ModuleType("google.auth")
    transport_mod = types.ModuleType("google.auth.transport")
    requests_mod = types.ModuleType("google.auth.transport.requests")
    oauth2_mod = types.ModuleType("google.oauth2")
    id_token_mod = types.ModuleType("google.oauth2.id_token")

    auth_mod.default = MagicMock(return_value=(creds or MagicMock(), "proj-1"))  # type: ignore[attr-defined]
    requests_mod.Request = MagicMock  # type: ignore[attr-defined]
    id_token_mod.fetch_id_token = MagicMock(return_value=id_token_value)  # type: ignore[attr-defined]
    oauth2_mod.id_token = id_token_mod  # type: ignore[attr-defined]
    google_mod.auth = auth_mod  # type: ignore[attr-defined]
    google_mod.oauth2 = oauth2_mod  # type: ignore[attr-defined]

    return {
        "google": google_mod,
        "google.auth": auth_mod,
        "google.auth.transport": transport_mod,
        "google.auth.transport.requests": requests_mod,
        "google.oauth2": oauth2_mod,
        "google.oauth2.id_token": id_token_mod,
    }


def _install_fake_bigquery() -> tuple[dict[str, types.ModuleType], MagicMock]:
    google_mod = types.ModuleType("google")
    cloud_mod = types.ModuleType("google.cloud")
    bq_mod = types.ModuleType("google.cloud.bigquery")
    bq_mod.ScalarQueryParameter = MagicMock(side_effect=lambda *args: args)  # type: ignore[attr-defined]
    bq_mod.QueryJobConfig = MagicMock(side_effect=lambda **kwargs: kwargs)  # type: ignore[attr-defined]
    cloud_mod.bigquery = bq_mod  # type: ignore[attr-defined]
    google_mod.cloud = cloud_mod  # type: ignore[attr-defined]
    return (
        {
            "google": google_mod,
            "google.cloud": cloud_mod,
            "google.cloud.bigquery": bq_mod,
        },
        MagicMock(),
    )


def test_vertex_token_provider_caches_and_refreshes() -> None:
    creds = MagicMock()
    creds.valid = True
    creds.expired = False
    creds.token = "tok-initial"

    modules = _install_fake_google_auth(creds=creds)
    with patch.dict(sys.modules, modules):
        provider = create_vertex_token_provider()
        assert provider() == "tok-initial"
        creds.refresh.assert_not_called()

        creds.expired = True

        def _refresh(_req: object) -> None:
            creds.token = "tok-refreshed"
            creds.expired = False

        creds.refresh.side_effect = _refresh
        assert provider() == "tok-refreshed"
        creds.refresh.assert_called_once()


def test_vertex_token_provider_raises_on_empty_token() -> None:
    creds = MagicMock()
    creds.valid = False
    creds.expired = True
    creds.token = ""

    modules = _install_fake_google_auth(creds=creds)
    with patch.dict(sys.modules, modules):
        provider = create_vertex_token_provider()
        with pytest.raises(RuntimeError, match="OAuth access token"):
            provider()


def test_cloud_run_id_token_provider() -> None:
    modules = _install_fake_google_auth(id_token_value="id-tok-abc")
    with patch.dict(sys.modules, modules):
        provider = create_cloud_run_id_token_provider("https://mcp.example.run.app")
        assert provider() == "id-tok-abc"

    bad_modules = _install_fake_google_auth(id_token_value="")
    with patch.dict(sys.modules, bad_modules):
        bad_provider = create_cloud_run_id_token_provider("https://mcp.example.run.app")
        with pytest.raises(RuntimeError, match="Cloud Run ID token"):
            bad_provider()


async def test_bigquery_metrics_reader_summarize_and_errors() -> None:
    modules, fake_client = _install_fake_bigquery()
    now = datetime.now(UTC)
    reader = BigQueryMetricsReader(project_id="proj-1", dataset="ds", client=fake_client)

    with patch.dict(sys.modules, modules):
        fake_client.query.return_value.result.return_value = [{"request_count": 0}]
        empty = await reader.summarize(window_minutes=60, backend=None)
        assert empty.request_count == 0
        assert empty.source == "bigquery"

        fake_client.query.return_value.result.return_value = [
            {
                "request_count": 4,
                "error_count": 1,
                "fallback_count": 2,
                "avg_ttft_ms": 112.345,
                "p95_latency_ms": 480.987,
                "total_cost_usd": 0.0025,
                "total_savings_usd": 0.001,
            }
        ]
        summary = await reader.summarize(window_minutes=30, backend="vllm")
        assert summary.request_count == 4
        assert summary.avg_ttft_ms == 112.34
        assert summary.p95_latency_ms == 480.99
        assert summary.backend_filter == "vllm"

        fake_client.query.return_value.result.return_value = [
            {
                "request_id": "req-err-1",
                "timestamp": now,
                "backend": "vllm",
                "model": "google/gemini-2.0-flash-001",
                "error_code": "inference_timeout",
                "fallback_reason": "primary_inference_timeout",
                "latency_ms": 5000.123,
            },
            {
                "request_id": "req-err-2",
                "timestamp": now.isoformat(),
                "backend": "fallback",
                "model": "google/gemini-2.0-flash-001",
                "error_code": None,
                "fallback_reason": None,
                "latency_ms": 200.0,
            },
        ]
        errs = await reader.recent_errors(limit=10, error_code="inference_timeout")
        assert errs.count == 2
        assert errs.errors[0].request_id == "req-err-1"
        assert errs.errors[1].error_code is None
        assert errs.source == "bigquery"


async def test_bigquery_metrics_sink_summarize() -> None:
    modules, fake_client = _install_fake_bigquery()
    sink = BigQueryMetricsSink(project_id="proj-1", dataset="ds", client=fake_client)

    with patch.dict(sys.modules, modules):
        fake_client.query.return_value.result.return_value = []
        assert (await sink.summarize())["request_count"] == 0

        fake_client.query.return_value.result.return_value = [
            {
                "request_count": 3,
                "error_count": 1,
                "fallback_count": 1,
                "avg_latency_ms": 250.555,
                "avg_ttft_ms": 95.123,
                "total_cost_usd": 0.0012,
                "total_savings_usd": 0.0008,
            }
        ]
        summary = await sink.summarize(caller_id="key:abc")
        assert summary["request_count"] == 3
        assert summary["avg_latency_ms"] == 250.56
        assert summary["avg_ttft_ms"] == 95.12


def test_default_metrics_reader_and_app_sink_wiring(tmp_path: Path) -> None:
    duck_settings = Settings(metrics_backend="duckdb", duckdb_path=str(tmp_path / "m.duckdb"))
    assert isinstance(_default_metrics_reader(duck_settings), DuckDBMetricsReader)

    bq_settings = Settings(metrics_backend="bigquery", gcp_project_id="proj-1")
    assert isinstance(_default_metrics_reader(bq_settings), BigQueryMetricsReader)

    app = create_app(settings=duck_settings)
    assert isinstance(app.state.gateway.metrics_sink, DuckDBMetricsSink)


async def test_vllm_client_refreshes_token_per_retry() -> None:
    seen_auth: list[str] = []
    tokens = iter(["tok-1", "tok-2"])

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization", ""))
        if len(seen_auth) == 1:
            return httpx.Response(503, json={"error": "retry"})
        return httpx.Response(
            200,
            json={
                "id": "ok-1",
                "model": "google/gemini-2.0-flash-001",
                "choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    client = VLLMClient(
        base_url="https://vertex.example/v1",
        model="google/gemini-2.0-flash-001",
        max_retries=1,
        http_client=http_client,
        auth_token_provider=lambda: next(tokens),
    )
    try:
        resp = await client.complete(
            ChatCompletionRequest(messages=[ChatMessage(role="user", content="ping")]),
            request_id="req-retry-1",
            route_reason="primary_cost_optimized",
        )
        assert resp.content == "hi"
        assert seen_auth == ["Bearer tok-1", "Bearer tok-2"]
    finally:
        await http_client.aclose()


async def test_mcp_client_builds_auth_headers() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"])
    no_auth = MCPToolClient(server_url="http://localhost:8002/mcp", policy=policy)
    assert await no_auth._auth_headers() is None

    with_auth = MCPToolClient(
        server_url="https://mcp.example.run.app/mcp",
        policy=policy,
        auth_token_provider=lambda: "cloud-run-id-token",
    )
    assert await with_auth._auth_headers() == {"Authorization": "Bearer cloud-run-id-token"}
