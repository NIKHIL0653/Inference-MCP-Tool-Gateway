"""Policy-gated MCP Streamable HTTP client with per-tool timeout enforcement."""

import asyncio
import time
from collections.abc import Callable
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from gateway.domain.exceptions import InferenceTimeoutError, ToolPolicyError
from gateway.domain.models import ToolCallRequest, ToolCallResult
from gateway.domain.tool_policy import ToolCallPolicy
from gateway.infra.logging import get_logger

logger = get_logger(__name__)


class MCPToolClient:
    """Connects to the standalone FastMCP server with allowlist and timeout guards."""

    def __init__(
        self,
        *,
        server_url: str,
        policy: ToolCallPolicy,
        timeout_s: float = 5.0,
        auth_token_provider: Callable[[], str] | None = None,
    ) -> None:
        self._server_url = server_url
        self._policy = policy
        self._timeout_s = timeout_s
        self._auth_token_provider = auth_token_provider

    async def _auth_headers(self) -> dict[str, str] | None:
        if self._auth_token_provider is None:
            return None
        token = await asyncio.to_thread(self._auth_token_provider)
        return {"Authorization": f"Bearer {token}"}

    async def list_tools(self) -> list[str]:
        """Discover remote MCP tools filtered through the read-only allowlist."""

        async def _discover() -> list[str]:
            headers = await self._auth_headers()
            async with (
                streamablehttp_client(self._server_url, headers=headers) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                result = await session.list_tools()
                return [
                    tool.name for tool in result.tools if tool.name in self._policy.allowed_tools
                ]

        try:
            return await asyncio.wait_for(_discover(), timeout=self._timeout_s)
        except TimeoutError as exc:
            raise InferenceTimeoutError(
                "MCP tool discovery timed out",
                details={"server_url": self._server_url, "timeout_s": self._timeout_s},
            ) from exc

    async def call_tool(
        self,
        call: ToolCallRequest,
        *,
        request_id: str,
        calls_so_far: int = 0,
    ) -> ToolCallResult:
        """Validate policy & budget, then invoke the tool with strict timeout."""
        self._policy.validate_tool_call(call.tool_name, calls_so_far=calls_so_far)
        start = time.perf_counter()

        async def _invoke() -> tuple[dict[str, Any] | list[Any] | str, bool]:  # Any: JSON output
            headers = await self._auth_headers()
            async with (
                streamablehttp_client(self._server_url, headers=headers) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                res = await session.call_tool(call.tool_name, call.arguments)
                structured = res.structuredContent
                if structured is not None:
                    return structured, bool(res.isError)
                texts = [str(getattr(block, "text", "")) for block in (res.content or [])]
                return "\n".join(texts), bool(res.isError)

        try:
            content, is_error = await asyncio.wait_for(_invoke(), timeout=self._timeout_s)
        except TimeoutError as exc:
            logger.warning(
                "mcp_tool_timeout",
                request_id=request_id,
                tool_name=call.tool_name,
                timeout_s=self._timeout_s,
            )
            raise InferenceTimeoutError(
                f"MCP tool '{call.tool_name}' timed out after {self._timeout_s}s",
                details={"tool_name": call.tool_name, "timeout_s": self._timeout_s},
            ) from exc
        except ToolPolicyError:
            raise

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info(
            "mcp_tool_called",
            request_id=request_id,
            tool_name=call.tool_name,
            latency_ms=latency_ms,
            is_error=is_error,
        )
        return ToolCallResult(
            tool_name=call.tool_name,
            content=content,
            latency_ms=latency_ms,
            is_error=is_error,
        )
