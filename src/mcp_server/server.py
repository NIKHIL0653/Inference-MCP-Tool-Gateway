"""Standalone FastMCP server supporting stdio and Streamable HTTP transports."""

import argparse
from typing import Literal

from mcp.server.fastmcp import FastMCP

from gateway.config import get_settings
from gateway.infra.logging import configure_logging
from mcp_server.schemas import (
    EstimateCostInput,
    EstimateCostResult,
    ModelHealthResult,
    QueryMetricsInput,
    QueryMetricsResult,
    RoutingRulesResult,
    SearchErrorsInput,
    SearchErrorsResult,
)
from mcp_server.tools.ops_tools import OpsToolService


def create_mcp_server(
    service: OpsToolService | None = None,
    *,
    host: str = "0.0.0.0",
    port: int = 8002,
) -> FastMCP:
    """Build and configure the FastMCP server with read-only operational tools."""
    ops = service or OpsToolService(get_settings())
    mcp = FastMCP(
        name="infer-mcp-gateway-tools",
        instructions=(
            "Read-only enterprise operational tools for inspecting inference backend health, "
            "metrics, estimated costs, recent errors, and adaptive routing rules."
        ),
        host=host,
        port=port,
    )

    @mcp.tool()
    def get_model_health() -> ModelHealthResult:
        """Return configuration and status for primary and fallback inference backends."""
        return ops.get_model_health()

    @mcp.tool()
    async def query_inference_metrics(
        window_minutes: int = 60,
        backend: str | None = None,
    ) -> QueryMetricsResult:
        """Aggregate request count, errors, fallbacks, TTFT, p95 latency, and cost."""
        params = QueryMetricsInput(window_minutes=window_minutes, backend=backend)
        return await ops.query_inference_metrics(params)

    @mcp.tool()
    def estimate_request_cost(
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> EstimateCostResult:
        """Estimate itemized USD cost and savings vs the baseline fallback model."""
        params = EstimateCostInput(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        return ops.estimate_request_cost(params)

    @mcp.tool()
    async def search_recent_errors(
        limit: int = 10,
        error_code: str | None = None,
    ) -> SearchErrorsResult:
        """List recent failed inference requests, optionally filtered by error_code."""
        params = SearchErrorsInput(limit=limit, error_code=error_code)
        return await ops.search_recent_errors(params)

    @mcp.tool()
    def list_routing_rules() -> RoutingRulesResult:
        """Return active routing thresholds, token/tool budgets, and tool allowlist."""
        return ops.list_routing_rules()

    return mcp


def main() -> None:
    """CLI entrypoint for launching the MCP server over stdio or Streamable HTTP."""
    parser = argparse.ArgumentParser(description="Run the infer-mcp-gateway FastMCP server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport mode (default: stdio)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind host for HTTP transport")
    parser.add_argument("--port", type=int, default=8002, help="Bind port for HTTP transport")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(log_level=settings.log_level, log_format=settings.log_format)

    transport: Literal["stdio", "streamable-http"] = args.transport
    server = create_mcp_server(OpsToolService(settings), host=args.host, port=args.port)
    server.run(transport=transport)


if __name__ == "__main__":
    main()
