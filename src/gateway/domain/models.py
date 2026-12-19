"""Core Pydantic v2 DTOs shared across transport, domain, and infra layers."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CircuitState(StrEnum):
    """Circuit breaker states for an inference backend."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class BackendName(StrEnum):
    """Logical inference backend identifiers."""

    VLLM = "vllm"
    MOCK = "mock"
    FALLBACK = "fallback"


Role = Literal["system", "user", "assistant", "tool"]


class ChatMessage(BaseModel):
    """Single message in an OpenAI-compatible conversation."""

    model_config = ConfigDict(frozen=True)

    role: Role
    content: str
    name: str | None = None


class ChatCompletionRequest(BaseModel):
    """Validated gateway chat completion request."""

    model_config = ConfigDict(frozen=True)

    messages: list[ChatMessage] = Field(min_length=1)
    model: str | None = None
    max_tokens: int = Field(default=512, ge=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    stream: bool = False
    prefer_backend: BackendName | None = None
    latency_sla_ms: int | None = Field(default=None, gt=0)
    complexity_hint: Literal["low", "medium", "high"] | None = None

    def estimate_prompt_tokens(self) -> int:
        """Fast char-based token estimate (~4 chars/token) for routing decisions."""
        total_chars = sum(len(msg.content) + len(msg.role) for msg in self.messages)
        return max(1, (total_chars + 3) // 4)


class TokenUsage(BaseModel):
    """Token counts returned by or estimated for a completion."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class RouteDecision(BaseModel):
    """Explainable routing decision produced by RouterPolicy."""

    model_config = ConfigDict(frozen=True)

    backend: BackendName
    model: str
    reason: str
    estimated_prompt_tokens: int = Field(ge=0)
    circuit_state: CircuitState
    is_fallback: bool = False


class ChatCompletionResponse(BaseModel):
    """Normalized non-streaming chat completion response."""

    model_config = ConfigDict(frozen=True)

    id: str
    model: str
    backend: BackendName
    content: str
    usage: TokenUsage
    ttft_ms: float | None = Field(default=None, ge=0)
    latency_ms: float = Field(ge=0)
    estimated_cost_usd: float = Field(ge=0)
    route_reason: str
    fallback_reason: str | None = None


class StreamChunk(BaseModel):
    """Single normalized streaming token/delta event."""

    model_config = ConfigDict(frozen=True)

    id: str
    model: str
    backend: BackendName
    delta: str
    finish_reason: str | None = None
    usage: TokenUsage | None = None


class ToolCallRequest(BaseModel):
    """Validated MCP tool invocation request."""

    model_config = ConfigDict(frozen=True)

    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)  # Any: tool JSON schema args


class ToolCallResult(BaseModel):
    """Result returned from an MCP tool invocation."""

    model_config = ConfigDict(frozen=True)

    tool_name: str
    content: dict[str, Any] | list[Any] | str  # Any: arbitrary JSON tool output
    latency_ms: float = Field(ge=0)
    is_error: bool = False


class InferenceMetric(BaseModel):
    """Single ledger row captured for every completed or aborted request."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    caller_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    backend: BackendName
    model: str
    route_reason: str
    fallback_reason: str | None = None
    status: Literal["ok", "error", "cancelled"]
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    ttft_ms: float | None = Field(default=None, ge=0)
    latency_ms: float = Field(ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0)
    savings_usd: float = Field(default=0.0, ge=0)
    cache_hit: bool = False
    error_code: str | None = None
