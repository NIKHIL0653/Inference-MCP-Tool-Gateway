"""Unit tests for RouterPolicy adaptive routing decisions."""

import pytest

from gateway.domain import (
    BackendName,
    ChatCompletionRequest,
    ChatMessage,
    CircuitState,
    RouterPolicy,
)


def _req(
    content: str = "hello",
    *,
    prefer_backend: BackendName | None = None,
    latency_sla_ms: int | None = None,
    complexity_hint: str | None = None,
) -> ChatCompletionRequest:
    return ChatCompletionRequest(
        messages=[ChatMessage(role="user", content=content)],
        prefer_backend=prefer_backend,
        latency_sla_ms=latency_sla_ms,
        complexity_hint=complexity_hint,  # type: ignore[arg-type]
    )


def test_router_invalid_thresholds() -> None:
    with pytest.raises(ValueError, match="complex_token_threshold"):
        RouterPolicy(complex_token_threshold=0)
    with pytest.raises(ValueError, match="tight_latency_sla_ms"):
        RouterPolicy(tight_latency_sla_ms=0)


def test_routes_to_primary_by_default() -> None:
    policy = RouterPolicy(primary_backend=BackendName.VLLM)
    decision = policy.select_backend(_req("short prompt"))

    assert decision.backend is BackendName.VLLM
    assert decision.reason == "primary_cost_optimized"
    assert decision.is_fallback is False
    assert policy.rules["primary_backend"] == "vllm"


def test_routes_to_fallback_when_circuit_open() -> None:
    policy = RouterPolicy()
    decision = policy.select_backend(_req("short"), circuit_state=CircuitState.OPEN)

    assert decision.backend is BackendName.FALLBACK
    assert decision.reason == "circuit_open"
    assert decision.is_fallback is True


def test_routes_to_primary_as_half_open_probe() -> None:
    policy = RouterPolicy()
    decision = policy.select_backend(_req("short"), circuit_state=CircuitState.HALF_OPEN)

    assert decision.backend is BackendName.VLLM
    assert decision.reason == "half_open_probe"
    assert decision.is_fallback is False


def test_routes_to_fallback_on_complexity_tokens_sla_or_preference() -> None:
    policy = RouterPolicy(complex_token_threshold=50, tight_latency_sla_ms=1000)

    by_pref = policy.select_backend(_req("hi", prefer_backend=BackendName.FALLBACK))
    assert by_pref.reason == "caller_preferred_fallback"

    by_hint = policy.select_backend(_req("hi", complexity_hint="high"))
    assert by_hint.reason == "high_complexity_hint"

    by_tokens = policy.select_backend(_req("x" * 250))
    assert by_tokens.reason == "prompt_exceeds_token_threshold"

    by_sla = policy.select_backend(_req("hi", latency_sla_ms=500))
    assert by_sla.reason == "tight_latency_sla"


def test_configured_fallback_only_mode() -> None:
    policy = RouterPolicy(primary_backend=BackendName.FALLBACK)
    decision = policy.select_backend(_req("hi"))

    assert decision.backend is BackendName.FALLBACK
    assert decision.reason == "configured_fallback_only"
    assert decision.is_fallback is True
