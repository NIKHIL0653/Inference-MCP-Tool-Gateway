"""Strict Pydantic v2 schemas for read-only MCP operational tools."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class BackendHealthEntry(BaseModel):
    """Health snapshot for a single configured inference backend."""

    model_config = ConfigDict(frozen=True)

    backend: str
    model: str
    endpoint: str
    configured: bool
    status: Literal["configured", "missing_credentials", "mock_mode"]


class ModelHealthResult(BaseModel):
    """Output schema for `get_model_health`."""

    model_config = ConfigDict(frozen=True)

    app_env: str
    active_primary_backend: str
    backends: list[BackendHealthEntry]


class QueryMetricsInput(BaseModel):
    """Input schema for `query_inference_metrics`."""

    model_config = ConfigDict(frozen=True)

    window_minutes: int = Field(default=60, ge=1, le=10080)
    backend: str | None = Field(default=None, max_length=64)


class QueryMetricsResult(BaseModel):
    """Output schema for `query_inference_metrics`."""

    model_config = ConfigDict(frozen=True)

    window_minutes: int
    backend_filter: str | None
    request_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    fallback_count: int = Field(ge=0)
    avg_ttft_ms: float | None = Field(default=None, ge=0)
    p95_latency_ms: float | None = Field(default=None, ge=0)
    total_cost_usd: float = Field(ge=0)
    total_savings_usd: float = Field(ge=0)
    source: str


class EstimateCostInput(BaseModel):
    """Input schema for `estimate_request_cost`."""

    model_config = ConfigDict(frozen=True)

    model: str = Field(min_length=1, max_length=128)
    prompt_tokens: int = Field(ge=0, le=10_000_000)
    completion_tokens: int = Field(ge=0, le=10_000_000)


class EstimateCostResult(BaseModel):
    """Output schema for `estimate_request_cost`."""

    model_config = ConfigDict(frozen=True)

    model: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float = Field(ge=0)
    estimated_savings_vs_baseline_usd: float = Field(ge=0)
    baseline_model: str


class SearchErrorsInput(BaseModel):
    """Input schema for `search_recent_errors`."""

    model_config = ConfigDict(frozen=True)

    limit: int = Field(default=10, ge=1, le=100)
    error_code: str | None = Field(default=None, max_length=64)


class ErrorRecord(BaseModel):
    """Single recent error row from the inference ledger."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    timestamp: datetime
    backend: str
    model: str
    error_code: str | None
    fallback_reason: str | None
    latency_ms: float


class SearchErrorsResult(BaseModel):
    """Output schema for `search_recent_errors`."""

    model_config = ConfigDict(frozen=True)

    count: int = Field(ge=0)
    error_code_filter: str | None
    errors: list[ErrorRecord]
    source: str


class RoutingRulesResult(BaseModel):
    """Output schema for `list_routing_rules`."""

    model_config = ConfigDict(frozen=True)

    primary_backend: str
    primary_model: str
    fallback_model: str
    complex_token_threshold: int
    tight_latency_sla_ms: int
    max_output_tokens: int
    max_tool_calls: int
    allowed_tools: list[str]
