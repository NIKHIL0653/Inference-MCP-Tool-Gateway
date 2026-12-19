"""Adaptive request routing policy with zero cloud/framework dependencies."""

from gateway.domain.models import (
    BackendName,
    ChatCompletionRequest,
    CircuitState,
    RouteDecision,
)


class RouterPolicy:
    """Selects primary (vLLM/mock) or fallback cloud model per request."""

    def __init__(
        self,
        *,
        primary_backend: BackendName = BackendName.VLLM,
        primary_model: str = "Qwen/Qwen2.5-7B-Instruct",
        fallback_model: str = "gemini-2.0-flash",
        complex_token_threshold: int = 2000,
        tight_latency_sla_ms: int = 1500,
    ) -> None:
        if complex_token_threshold < 1:
            raise ValueError("complex_token_threshold must be >= 1")
        if tight_latency_sla_ms < 1:
            raise ValueError("tight_latency_sla_ms must be >= 1")

        self._primary_backend = primary_backend
        self._primary_model = primary_model
        self._fallback_model = fallback_model
        self._complex_token_threshold = complex_token_threshold
        self._tight_latency_sla_ms = tight_latency_sla_ms

    @property
    def rules(self) -> dict[str, str | int]:
        """Expose current routing rules for MCP introspection tools."""
        return {
            "primary_backend": self._primary_backend.value,
            "primary_model": self._primary_model,
            "fallback_model": self._fallback_model,
            "complex_token_threshold": self._complex_token_threshold,
            "tight_latency_sla_ms": self._tight_latency_sla_ms,
        }

    def select_backend(
        self,
        request: ChatCompletionRequest,
        *,
        circuit_state: CircuitState = CircuitState.CLOSED,
    ) -> RouteDecision:
        """Choose the target backend and return a structured explanation."""
        prompt_tokens = request.estimate_prompt_tokens()

        if self._primary_backend is BackendName.FALLBACK:
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="configured_fallback_only",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        if request.prefer_backend is BackendName.FALLBACK:
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="caller_preferred_fallback",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        if circuit_state is CircuitState.OPEN:
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="circuit_open",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        if request.complexity_hint == "high":
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="high_complexity_hint",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        if prompt_tokens >= self._complex_token_threshold:
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="prompt_exceeds_token_threshold",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        if (
            request.latency_sla_ms is not None
            and request.latency_sla_ms < self._tight_latency_sla_ms
        ):
            return RouteDecision(
                backend=BackendName.FALLBACK,
                model=self._fallback_model,
                reason="tight_latency_sla",
                estimated_prompt_tokens=prompt_tokens,
                circuit_state=circuit_state,
                is_fallback=True,
            )

        reason = (
            "half_open_probe"
            if circuit_state is CircuitState.HALF_OPEN
            else "primary_cost_optimized"
        )
        return RouteDecision(
            backend=self._primary_backend,
            model=self._primary_model,
            reason=reason,
            estimated_prompt_tokens=prompt_tokens,
            circuit_state=circuit_state,
            is_fallback=False,
        )
