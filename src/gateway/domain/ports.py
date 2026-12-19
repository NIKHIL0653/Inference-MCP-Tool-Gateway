"""Domain port interfaces (PEP 544 Protocols) for dependency inversion."""

from collections.abc import AsyncIterator
from typing import Protocol

from gateway.domain.models import (
    BackendName,
    ChatCompletionRequest,
    ChatCompletionResponse,
    InferenceMetric,
    StreamChunk,
    ToolCallRequest,
    ToolCallResult,
)


class LLMBackend(Protocol):
    """Contract implemented by vLLM, mock_vllm, and cloud fallback adapters."""

    @property
    def name(self) -> BackendName: ...

    @property
    def model(self) -> str: ...

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
        route_reason: str,
    ) -> ChatCompletionResponse: ...

    def stream(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
    ) -> AsyncIterator[StreamChunk]: ...


class MCPBridge(Protocol):
    """Contract for policy-gated MCP tool discovery and execution."""

    async def list_tools(self) -> list[str]: ...

    async def call_tool(
        self,
        call: ToolCallRequest,
        *,
        request_id: str,
    ) -> ToolCallResult: ...


class MetricsSink(Protocol):
    """Contract for durable inference metrics & audit ledger sinks."""

    async def record(self, metric: InferenceMetric) -> None: ...

    async def summarize(self, *, caller_id: str | None = None) -> dict[str, float | int]: ...
