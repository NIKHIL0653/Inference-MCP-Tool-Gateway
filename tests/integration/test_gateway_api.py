"""Integration tests for the Gateway API, VLLMClient, fallback, SSE, and auth."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
import pytest
from inference.mock_vllm.app import app as mock_vllm_app
from inference.mock_vllm.app import state as mock_state
from pydantic import SecretStr

from gateway.app import create_app
from gateway.config import Settings
from gateway.domain import (
    BackendName,
    BackendUnavailableError,
    ChatCompletionRequest,
    ChatCompletionResponse,
    CircuitBreaker,
    InferenceTimeoutError,
    StreamChunk,
    TokenUsage,
    ToolCallPolicy,
    ToolCallRequest,
    ToolPolicyError,
)
from gateway.infra.fallback_client import FallbackLLMClient
from gateway.infra.mcp_client import MCPToolClient
from gateway.infra.metrics_sink import InMemoryMetricsSink
from gateway.infra.vllm_client import VLLMClient

API_KEY = "integration-secret-key"
AUTH_HEADERS = {"Authorization": f"Bearer {API_KEY}"}


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "local",
        "log_format": "json",
        "gateway_api_key": SecretStr(API_KEY),
        "inference_backend": "vllm",
        "vllm_base_url": "http://mock-vllm/v1",
        "vllm_model": "Qwen/Qwen2.5-7B-Instruct",
        "vllm_max_retries": 1,
        "fallback_base_url": "http://mock-fallback/v1",
        "fallback_model": "gemini-2.0-flash",
        "fallback_api_key": SecretStr("fake-fallback-key"),
        "fallback_max_retries": 0,
        "cb_failure_threshold": 1,
        "cb_recovery_timeout_s": 60.0,
        "router_max_output_tokens": 512,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _make_mock_vllm_client(max_retries: int = 1) -> VLLMClient:
    transport = httpx.ASGITransport(app=mock_vllm_app)
    http_client = httpx.AsyncClient(transport=transport, base_url="http://mock-vllm")
    return VLLMClient(
        base_url="http://mock-vllm/v1",
        model="Qwen/Qwen2.5-7B-Instruct",
        backend_name=BackendName.VLLM,
        max_retries=max_retries,
        http_client=http_client,
    )


class _StubFallbackClient:
    @property
    def name(self) -> BackendName:
        return BackendName.FALLBACK

    @property
    def model(self) -> str:
        return "gemini-2.0-flash"

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
        route_reason: str,
    ) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            id=f"fb-{request_id}",
            model=self.model,
            backend=BackendName.FALLBACK,
            content="[fallback] handled",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5),
            ttft_ms=5.0,
            latency_ms=10.0,
            estimated_cost_usd=0.0001,
            route_reason=route_reason,
        )

    async def stream(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
    ) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(
            id=f"fb-{request_id}",
            model=self.model,
            backend=BackendName.FALLBACK,
            delta="[fallback]",
            finish_reason="stop",
        )


class _FailingFallbackClient(_StubFallbackClient):
    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
        route_reason: str,
    ) -> ChatCompletionResponse:
        raise BackendUnavailableError("fallback down too")


@pytest.fixture(autouse=True)
def _reset_mock_vllm() -> None:
    mock_state.fail_mode = False
    mock_state.ttft_delay_ms = 0


async def test_health_and_readiness_endpoints() -> None:
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(),
        fallback_client=_StubFallbackClient(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        h = await client.get("/healthz")
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        r = await client.get("/readyz")
        assert r.status_code == 200
        assert r.json()["circuit_state"] == "closed"


async def test_auth_rejects_missing_and_invalid_keys() -> None:
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(),
        fallback_client=_StubFallbackClient(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        missing = await client.post(
            "/v1/route/explain",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "authentication_failed"

        bad = await client.post(
            "/v1/route/explain",
            headers={"Authorization": "Bearer wrong-key"},
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert bad.status_code == 401


async def test_happy_path_json_completion_and_metrics_and_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sink = InMemoryMetricsSink()
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(),
        fallback_client=_StubFallbackClient(),
        metrics_sink=sink,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        explain = await client.post(
            "/v1/route/explain",
            headers={**AUTH_HEADERS, "X-Request-ID": "req-explain-1"},
            json={"messages": [{"role": "user", "content": "hello"}]},
        )
        assert explain.status_code == 200
        assert explain.headers["X-Request-ID"] == "req-explain-1"
        assert explain.json()["backend"] == "vllm"

        resp = await client.post(
            "/v1/chat/completions",
            headers={**AUTH_HEADERS, "X-Request-ID": "req-happy-1"},
            json={"messages": [{"role": "user", "content": "ping"}]},
        )
        assert resp.status_code == 200
        assert resp.headers["X-Request-ID"] == "req-happy-1"
        body = resp.json()
        assert body["backend"] == "vllm"
        assert body["content"] == "[mock-vllm] Echo: ping"
        assert body["fallback_reason"] is None

        summary = await client.get("/v1/metrics/summary", headers=AUTH_HEADERS)
        assert summary.status_code == 200
        s = summary.json()
        assert s["request_count"] == 1
        assert s["error_count"] == 0
        assert s["fallback_count"] == 0
        assert s["circuit_state"] == "closed"

    stdout = capsys.readouterr().out
    assert "req-happy-1" in stdout
    json_lines = [line for line in stdout.splitlines() if line.startswith("{")]
    assert any(json.loads(line).get("request_id") == "req-happy-1" for line in json_lines)


async def test_sse_streaming_completion() -> None:
    sink = InMemoryMetricsSink()
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(),
        fallback_client=_StubFallbackClient(),
        metrics_sink=sink,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        resp = await client.post(
            "/v1/chat/completions",
            headers=AUTH_HEADERS,
            json={"messages": [{"role": "user", "content": "stream me"}], "stream": True},
        )
        assert resp.status_code == 200
        text = resp.text
        assert "event: chunk" in text
        assert "[mock-vllm]" in text
        assert "event: done" in text

    summary = await sink.summarize()
    assert summary["request_count"] == 1
    assert summary["error_count"] == 0


async def test_fallback_on_503_opens_circuit_breaker() -> None:
    mock_state.fail_mode = True
    sink = InMemoryMetricsSink()
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout_s=60.0)
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(max_retries=1),
        fallback_client=_StubFallbackClient(),
        metrics_sink=sink,
        circuit_breaker=breaker,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        first = await client.post(
            "/v1/chat/completions",
            headers=AUTH_HEADERS,
            json={"messages": [{"role": "user", "content": "hello"}]},
        )
        assert first.status_code == 200
        first_body = first.json()
        assert first_body["backend"] == "fallback"
        assert first_body["fallback_reason"] == "primary_backend_unavailable"

        second = await client.post(
            "/v1/chat/completions",
            headers=AUTH_HEADERS,
            json={"messages": [{"role": "user", "content": "hello again"}]},
        )
        assert second.status_code == 200
        second_body = second.json()
        assert second_body["backend"] == "fallback"
        assert second_body["fallback_reason"] == "circuit_open"

    summary = await sink.summarize()
    assert summary["request_count"] == 2
    assert summary["fallback_count"] == 2


async def test_both_backends_unavailable_returns_503_and_records_error() -> None:
    mock_state.fail_mode = True
    sink = InMemoryMetricsSink()
    app = create_app(
        settings=_make_settings(),
        primary_client=_make_mock_vllm_client(max_retries=0),
        fallback_client=_FailingFallbackClient(),
        metrics_sink=sink,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        resp = await client.post(
            "/v1/chat/completions",
            headers=AUTH_HEADERS,
            json={"messages": [{"role": "user", "content": "fail"}]},
        )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "backend_unavailable"

    summary = await sink.summarize()
    assert summary["error_count"] == 1


async def test_output_token_budget_cap_returns_429() -> None:
    app = create_app(
        settings=_make_settings(router_max_output_tokens=64),
        primary_client=_make_mock_vllm_client(),
        fallback_client=_StubFallbackClient(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gateway",
    ) as client:
        resp = await client.post(
            "/v1/chat/completions",
            headers=AUTH_HEADERS,
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 128},
        )
        assert resp.status_code == 429
        assert resp.json()["error"]["code"] == "budget_exceeded"


async def test_fallback_client_constructor_defaults() -> None:
    client = FallbackLLMClient(
        base_url="https://example.invalid/v1",
        model="gemini-2.0-flash",
        api_key="test-key",
    )
    assert client.name is BackendName.FALLBACK
    assert client.model == "gemini-2.0-flash"
    await client.aclose()


async def test_mcp_client_policy_denial_and_timeout() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"], max_tool_calls=2)
    client = MCPToolClient(server_url="http://localhost:8002/mcp", policy=policy, timeout_s=0.05)

    with pytest.raises(ToolPolicyError):
        await client.call_tool(ToolCallRequest(tool_name="delete_all"), request_id="req-1")

    @asynccontextmanager
    async def _hang(*args: object, **kwargs: object) -> AsyncIterator[None]:
        await asyncio.sleep(1.0)
        yield

    with (
        patch("gateway.infra.mcp_client.streamablehttp_client", side_effect=_hang),
        pytest.raises(InferenceTimeoutError),
    ):
        await client.list_tools()
