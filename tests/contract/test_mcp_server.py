"""Contract tests for the standalone FastMCP operational tools server."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import SecretStr

from gateway.config import Settings
from mcp_server.schemas import QueryMetricsInput, QueryMetricsResult, SearchErrorsResult
from mcp_server.server import create_mcp_server
from mcp_server.tools.ops_tools import OpsToolService

EXPECTED_TOOLS = {
    "get_model_health",
    "query_inference_metrics",
    "estimate_request_cost",
    "search_recent_errors",
    "list_routing_rules",
}


def _make_settings(db_path: Path) -> Settings:
    return Settings(
        app_env="local",
        inference_backend="mock",
        fallback_api_key=SecretStr("test-fallback-key"),
        duckdb_path=str(db_path),
    )


def _seed_duckdb(db_path: Path) -> None:
    now = datetime.now(UTC)
    with duckdb.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE inference_metrics (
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
        )
        rows = [
            (
                "req-1",
                "caller-a",
                now - timedelta(minutes=5),
                "vllm",
                "Qwen/Qwen2.5-7B-Instruct",
                "primary_cost_optimized",
                None,
                "ok",
                100,
                50,
                120.0,
                400.0,
                0.001,
                0.002,
                False,
                None,
            ),
            (
                "req-2",
                "caller-a",
                now - timedelta(minutes=2),
                "fallback",
                "gemini-2.0-flash",
                "circuit_open",
                "circuit_open",
                "error",
                200,
                0,
                None,
                1200.0,
                0.0,
                0.0,
                False,
                "inference_timeout",
            ),
            (
                "req-old",
                "caller-b",
                now - timedelta(hours=5),
                "vllm",
                "Qwen/Qwen2.5-7B-Instruct",
                "primary_cost_optimized",
                None,
                "ok",
                50,
                50,
                100.0,
                300.0,
                0.0005,
                0.001,
                False,
                None,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO inference_metrics VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            rows,
        )


def _extract_json(call_result: object) -> dict[str, object]:
    # FastMCP call_tool returns (content_blocks, structured_dict) in mcp>=1.x
    if (
        isinstance(call_result, tuple)
        and len(call_result) == 2
        and isinstance(call_result[1], dict)
    ):
        return call_result[1]
    if isinstance(call_result, list) and call_result:
        text = getattr(call_result[0], "text", "")
        parsed = json.loads(text)
        assert isinstance(parsed, dict)
        return parsed
    raise AssertionError(f"Unexpected call_tool result shape: {type(call_result)!r}")


async def test_tool_discovery_and_schemas(tmp_path: Path) -> None:
    server = create_mcp_server(OpsToolService(_make_settings(tmp_path / "missing.duckdb")))
    tools = await server.list_tools()

    names = {tool.name for tool in tools}
    assert names == EXPECTED_TOOLS
    for tool in tools:
        assert tool.description
        assert tool.inputSchema.get("type") == "object"


async def test_static_tools_happy_path(tmp_path: Path) -> None:
    server = create_mcp_server(OpsToolService(_make_settings(tmp_path / "missing.duckdb")))

    health = _extract_json(await server.call_tool("get_model_health", {}))
    assert health["active_primary_backend"] == "mock"
    backends = health["backends"]
    assert isinstance(backends, list) and len(backends) == 2

    rules = _extract_json(await server.call_tool("list_routing_rules", {}))
    assert rules["primary_backend"] == "mock"
    assert rules["max_tool_calls"] == 3

    cost = _extract_json(
        await server.call_tool(
            "estimate_request_cost",
            {
                "model": "Qwen/Qwen2.5-7B-Instruct",
                "prompt_tokens": 1_000_000,
                "completion_tokens": 1_000_000,
            },
        )
    )
    assert cost["estimated_cost_usd"] == 0.15
    assert cost["estimated_savings_vs_baseline_usd"] == 0.35


async def test_empty_duckdb_returns_clean_defaults(tmp_path: Path) -> None:
    server = create_mcp_server(OpsToolService(_make_settings(tmp_path / "nonexistent.duckdb")))

    metrics = _extract_json(await server.call_tool("query_inference_metrics", {}))
    assert metrics["request_count"] == 0
    assert metrics["source"] == "duckdb:empty"

    errors = _extract_json(await server.call_tool("search_recent_errors", {}))
    assert errors["count"] == 0
    assert errors["source"] == "duckdb:empty"


async def test_duckdb_metrics_and_error_queries(tmp_path: Path) -> None:
    db_path = tmp_path / "metrics.duckdb"
    _seed_duckdb(db_path)
    server = create_mcp_server(OpsToolService(_make_settings(db_path)))

    recent = _extract_json(
        await server.call_tool("query_inference_metrics", {"window_minutes": 60})
    )
    assert recent["request_count"] == 2
    assert recent["error_count"] == 1
    assert recent["fallback_count"] == 1
    assert recent["source"] == "duckdb"

    vllm_only = _extract_json(
        await server.call_tool(
            "query_inference_metrics",
            {"window_minutes": 60, "backend": "vllm"},
        )
    )
    assert vllm_only["request_count"] == 1
    assert vllm_only["error_count"] == 0

    no_match = _extract_json(
        await server.call_tool(
            "query_inference_metrics",
            {"window_minutes": 60, "backend": "does-not-exist"},
        )
    )
    assert no_match["request_count"] == 0

    errors = _extract_json(
        await server.call_tool(
            "search_recent_errors",
            {"limit": 10, "error_code": "inference_timeout"},
        )
    )
    assert errors["count"] == 1
    err_list = errors["errors"]
    assert isinstance(err_list, list)
    assert err_list[0]["request_id"] == "req-2"


async def test_invalid_arguments_rejected(tmp_path: Path) -> None:
    server = create_mcp_server(OpsToolService(_make_settings(tmp_path / "missing.duckdb")))

    with pytest.raises(ToolError):
        await server.call_tool(
            "estimate_request_cost",
            {"model": "gemini-2.0-flash", "prompt_tokens": -5, "completion_tokens": 10},
        )

    with pytest.raises(ToolError):
        await server.call_tool("query_inference_metrics", {"window_minutes": 0})

    with pytest.raises(ToolError):
        await server.call_tool("search_recent_errors", {"limit": 500})


class _SlowReader:
    async def summarize(self, *, window_minutes: int, backend: str | None) -> QueryMetricsResult:
        await asyncio.sleep(1.0)
        raise AssertionError("Should have timed out")

    async def recent_errors(self, *, limit: int, error_code: str | None) -> SearchErrorsResult:
        await asyncio.sleep(1.0)
        raise AssertionError("Should have timed out")


async def test_tool_timeout_enforced(tmp_path: Path) -> None:
    service = OpsToolService(
        _make_settings(tmp_path / "missing.duckdb"), metrics_reader=_SlowReader()
    )
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(
            service.query_inference_metrics(QueryMetricsInput(window_minutes=60)),
            timeout=0.05,
        )
