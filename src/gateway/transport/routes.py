"""FastAPI transport routes for adaptive inference, SSE streaming, and metrics."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from sse_starlette.sse import EventSourceResponse

from gateway.config import Settings
from gateway.domain.circuit_breaker import CircuitBreaker
from gateway.domain.cost import CostCalculator
from gateway.domain.exceptions import BackendUnavailableError, InferenceTimeoutError
from gateway.domain.models import (
    BackendName,
    ChatCompletionRequest,
    ChatCompletionResponse,
    InferenceMetric,
    RouteDecision,
    TokenUsage,
)
from gateway.domain.ports import LLMBackend, MCPBridge, MetricsSink
from gateway.domain.router import RouterPolicy
from gateway.domain.tool_policy import ToolCallPolicy
from gateway.infra.logging import get_logger
from gateway.transport.auth import require_caller_id

logger = get_logger(__name__)

router = APIRouter()


@dataclass
class GatewayRuntime:
    """Wired runtime dependencies stored on `app.state.gateway`."""

    settings: Settings
    router_policy: RouterPolicy
    circuit_breaker: CircuitBreaker
    cost_calculator: CostCalculator
    tool_policy: ToolCallPolicy
    primary_client: LLMBackend
    fallback_client: LLMBackend
    mcp_client: MCPBridge | None
    metrics_sink: MetricsSink


def _get_runtime(request: Request) -> GatewayRuntime:
    runtime: GatewayRuntime = request.app.state.gateway
    return runtime


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> dict[str, str]:
    """Readiness probe including primary backend circuit-breaker state."""
    rt = _get_runtime(request)
    return {
        "status": "ready",
        "primary_backend": rt.primary_client.name.value,
        "circuit_state": rt.circuit_breaker.state.value,
    }


@router.post("/v1/route/explain", response_model=RouteDecision)
async def explain_route(
    payload: ChatCompletionRequest,
    request: Request,
    caller_id: str = Depends(require_caller_id),
) -> RouteDecision:
    """Return the adaptive routing decision without executing an LLM call."""
    rt = _get_runtime(request)
    rt.tool_policy.validate_output_tokens(payload.max_tokens)
    decision = rt.router_policy.select_backend(
        payload,
        circuit_state=rt.circuit_breaker.state,
    )
    logger.info(
        "route_explained",
        caller_id=caller_id,
        backend=decision.backend.value,
        reason=decision.reason,
    )
    return decision


@router.get("/v1/metrics/summary")
async def metrics_summary(
    request: Request,
    caller_id: str = Depends(require_caller_id),
) -> dict[str, float | int | str]:
    """Return aggregated inference metrics scoped to the authenticated caller."""
    rt = _get_runtime(request)
    summary = await rt.metrics_sink.summarize(caller_id=caller_id)
    return {
        **summary,
        "circuit_state": rt.circuit_breaker.state.value,
    }


@router.post("/v1/chat/completions", response_model=None)
async def chat_completions(
    payload: ChatCompletionRequest,
    request: Request,
    caller_id: str = Depends(require_caller_id),
) -> ChatCompletionResponse | EventSourceResponse:
    """Serve chat completions (JSON or SSE) with circuit-breaker fallback."""
    rt = _get_runtime(request)
    rt.tool_policy.validate_output_tokens(payload.max_tokens)
    request_id: str = getattr(request.state, "request_id", "req-unknown")
    decision = rt.router_policy.select_backend(
        payload,
        circuit_state=rt.circuit_breaker.state,
    )

    if payload.stream:
        return EventSourceResponse(
            _stream_with_metrics(
                rt=rt,
                payload=payload,
                decision=decision,
                request_id=request_id,
                caller_id=caller_id,
            )
        )

    return await _complete_with_fallback(
        rt=rt,
        payload=payload,
        decision=decision,
        request_id=request_id,
        caller_id=caller_id,
    )


async def _complete_with_fallback(
    *,
    rt: GatewayRuntime,
    payload: ChatCompletionRequest,
    decision: RouteDecision,
    request_id: str,
    caller_id: str,
) -> ChatCompletionResponse:
    use_primary = not decision.is_fallback and rt.circuit_breaker.allow_request()
    fallback_reason: str | None = decision.reason if decision.is_fallback else None

    if use_primary:
        try:
            result = await rt.primary_client.complete(
                payload,
                request_id=request_id,
                route_reason=decision.reason,
            )
            rt.circuit_breaker.record_success()
            savings = rt.cost_calculator.estimate_savings_usd(result.model, result.usage)
            await rt.metrics_sink.record(
                InferenceMetric(
                    request_id=request_id,
                    caller_id=caller_id,
                    backend=result.backend,
                    model=result.model,
                    route_reason=decision.reason,
                    status="ok",
                    prompt_tokens=result.usage.prompt_tokens,
                    completion_tokens=result.usage.completion_tokens,
                    ttft_ms=result.ttft_ms,
                    latency_ms=result.latency_ms,
                    estimated_cost_usd=result.estimated_cost_usd,
                    savings_usd=savings,
                )
            )
            return result
        except (BackendUnavailableError, InferenceTimeoutError) as exc:
            rt.circuit_breaker.record_failure()
            fallback_reason = f"primary_{exc.error_code}"
            logger.warning(
                "primary_backend_failed_falling_back",
                backend=rt.primary_client.name.value,
                error_code=exc.error_code,
                fallback_reason=fallback_reason,
                circuit_state=rt.circuit_breaker.state.value,
            )
    elif not decision.is_fallback:
        fallback_reason = "circuit_open"

    try:
        fallback_resp = await rt.fallback_client.complete(
            payload,
            request_id=request_id,
            route_reason=decision.reason,
        )
    except (BackendUnavailableError, InferenceTimeoutError) as exc:
        await rt.metrics_sink.record(
            InferenceMetric(
                request_id=request_id,
                caller_id=caller_id,
                backend=BackendName.FALLBACK,
                model=rt.fallback_client.model,
                route_reason=decision.reason,
                fallback_reason=fallback_reason,
                status="error",
                latency_ms=0.0,
                error_code=exc.error_code,
            )
        )
        raise

    enriched = fallback_resp.model_copy(update={"fallback_reason": fallback_reason})
    await rt.metrics_sink.record(
        InferenceMetric(
            request_id=request_id,
            caller_id=caller_id,
            backend=enriched.backend,
            model=enriched.model,
            route_reason=decision.reason,
            fallback_reason=fallback_reason,
            status="ok",
            prompt_tokens=enriched.usage.prompt_tokens,
            completion_tokens=enriched.usage.completion_tokens,
            ttft_ms=enriched.ttft_ms,
            latency_ms=enriched.latency_ms,
            estimated_cost_usd=enriched.estimated_cost_usd,
        )
    )
    return enriched


async def _stream_with_metrics(
    *,
    rt: GatewayRuntime,
    payload: ChatCompletionRequest,
    decision: RouteDecision,
    request_id: str,
    caller_id: str,
) -> AsyncIterator[dict[str, str]]:
    start = time.perf_counter()
    ttft_ms: float | None = None
    prompt_tokens = payload.estimate_prompt_tokens()
    completion_chars = 0
    status: str = "ok"
    error_code: str | None = None
    fallback_reason: str | None = decision.reason if decision.is_fallback else None
    use_primary = not decision.is_fallback and rt.circuit_breaker.allow_request()
    client: LLMBackend = rt.primary_client if use_primary else rt.fallback_client

    if not use_primary and not decision.is_fallback:
        fallback_reason = "circuit_open"

    try:
        async for chunk in client.stream(payload, request_id=request_id):
            if ttft_ms is None and chunk.delta:
                ttft_ms = round((time.perf_counter() - start) * 1000, 2)
            completion_chars += len(chunk.delta)
            event_payload = {
                "id": chunk.id,
                "model": chunk.model,
                "backend": chunk.backend.value,
                "delta": chunk.delta,
                "finish_reason": chunk.finish_reason,
                "route_reason": decision.reason,
                "fallback_reason": fallback_reason,
            }
            yield {"event": "chunk", "data": json.dumps(event_payload)}
        if use_primary:
            rt.circuit_breaker.record_success()
        yield {"event": "done", "data": "[DONE]"}
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except (BackendUnavailableError, InferenceTimeoutError) as exc:
        if use_primary:
            rt.circuit_breaker.record_failure()
        status = "error"
        error_code = exc.error_code
        yield {
            "event": "error",
            "data": json.dumps({"error": exc.error_code, "message": exc.message}),
        }
    finally:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=max(0, completion_chars // 4),
        )
        cost = rt.cost_calculator.estimate_cost_usd(client.model, usage)
        savings = rt.cost_calculator.estimate_savings_usd(client.model, usage)
        await rt.metrics_sink.record(
            InferenceMetric(
                request_id=request_id,
                caller_id=caller_id,
                backend=client.name,
                model=client.model,
                route_reason=decision.reason,
                fallback_reason=fallback_reason,
                status="ok"
                if status == "ok"
                else ("cancelled" if status == "cancelled" else "error"),
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                ttft_ms=ttft_ms,
                latency_ms=latency_ms,
                estimated_cost_usd=cost,
                savings_usd=savings,
                error_code=error_code,
            )
        )
