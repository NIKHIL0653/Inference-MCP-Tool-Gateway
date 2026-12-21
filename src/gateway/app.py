"""FastAPI application factory with clean lifespan wiring."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI

from gateway.config import Settings, get_settings
from gateway.domain.circuit_breaker import CircuitBreaker
from gateway.domain.cost import CostCalculator
from gateway.domain.models import BackendName
from gateway.domain.ports import LLMBackend, MCPBridge, MetricsSink
from gateway.domain.router import RouterPolicy
from gateway.domain.tool_policy import ToolCallPolicy
from gateway.infra.fallback_client import FallbackLLMClient
from gateway.infra.logging import configure_logging, get_logger
from gateway.infra.mcp_client import MCPToolClient
from gateway.infra.metrics_sink import build_metrics_sink
from gateway.infra.telemetry import configure_telemetry
from gateway.infra.vertex_auth import (
    create_cloud_run_id_token_provider,
    create_vertex_token_provider,
)
from gateway.infra.vllm_client import VLLMClient
from gateway.transport.middleware import RequestIDMiddleware, register_exception_handlers
from gateway.transport.routes import GatewayRuntime, router

logger = get_logger(__name__)


def create_app(
    *,
    settings: Settings | None = None,
    primary_client: LLMBackend | None = None,
    fallback_client: LLMBackend | None = None,
    mcp_client: MCPBridge | None = None,
    metrics_sink: MetricsSink | None = None,
    circuit_breaker: CircuitBreaker | None = None,
) -> FastAPI:
    """Create and configure the Gateway FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(log_level=cfg.log_level, log_format=cfg.log_format)
    configure_telemetry(cfg)

    cost_calc = CostCalculator(baseline_model=cfg.fallback_model)
    tool_policy = ToolCallPolicy(
        allowed_tools=cfg.allowed_tool_names,
        max_tool_calls=cfg.router_max_tool_calls,
        max_output_tokens=cfg.router_max_output_tokens,
    )
    token_provider = create_vertex_token_provider() if cfg.use_vertex_adc else None
    primary = primary_client or VLLMClient(
        base_url=cfg.vllm_base_url,
        model=cfg.vllm_model,
        api_key=cfg.vllm_api_key.get_secret_value(),
        backend_name=BackendName(cfg.inference_backend),
        connect_timeout_s=cfg.vllm_connect_timeout_s,
        request_timeout_s=cfg.vllm_request_timeout_s,
        ttft_timeout_s=cfg.vllm_ttft_timeout_s,
        max_retries=cfg.vllm_max_retries,
        cost_calculator=cost_calc,
        auth_token_provider=token_provider,
    )
    fallback = fallback_client or FallbackLLMClient(
        base_url=cfg.fallback_base_url,
        model=cfg.fallback_model,
        api_key=cfg.fallback_api_key.get_secret_value(),
        timeout_s=cfg.fallback_timeout_s,
        max_retries=cfg.fallback_max_retries,
        cost_calculator=cost_calc,
        auth_token_provider=token_provider,
    )
    mcp_url_parts = urlsplit(cfg.mcp_server_url)
    mcp_token_provider = (
        create_cloud_run_id_token_provider(f"{mcp_url_parts.scheme}://{mcp_url_parts.netloc}")
        if cfg.use_vertex_adc and mcp_url_parts.scheme == "https" and mcp_url_parts.netloc
        else None
    )
    bridge = mcp_client or MCPToolClient(
        server_url=cfg.mcp_server_url,
        policy=tool_policy,
        timeout_s=cfg.mcp_tool_timeout_s,
        auth_token_provider=mcp_token_provider,
    )
    sink = metrics_sink or build_metrics_sink(cfg)
    breaker = circuit_breaker or CircuitBreaker(
        failure_threshold=cfg.cb_failure_threshold,
        recovery_timeout_s=cfg.cb_recovery_timeout_s,
    )
    policy = RouterPolicy(
        primary_backend=BackendName(cfg.inference_backend),
        primary_model=cfg.vllm_model,
        fallback_model=cfg.fallback_model,
        complex_token_threshold=cfg.router_complex_token_threshold,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("gateway_starting", env=cfg.app_env, primary=cfg.inference_backend)
        try:
            yield
        finally:
            for client in (primary, fallback):
                aclose = getattr(client, "aclose", None)
                if callable(aclose):
                    await aclose()
            logger.info("gateway_stopped")

    app = FastAPI(
        title="infer-mcp-gateway",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.gateway = GatewayRuntime(
        settings=cfg,
        router_policy=policy,
        circuit_breaker=breaker,
        cost_calculator=cost_calc,
        tool_policy=tool_policy,
        primary_client=primary,
        fallback_client=fallback,
        mcp_client=bridge,
        metrics_sink=sink,
    )
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(router)
    return app
