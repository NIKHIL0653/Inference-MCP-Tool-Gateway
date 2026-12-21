"""12-Factor validated configuration for the inference and MCP gateway."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "dev", "prod"]
LogFormat = Literal["json", "console"]
InferenceBackend = Literal["vllm", "mock", "fallback"]
FallbackProvider = Literal["gemini", "groq"]
MetricsBackend = Literal["duckdb", "bigquery", "jsonl"]

DEFAULT_MCP_ALLOWED_TOOLS: tuple[str, ...] = (
    "get_model_health",
    "query_inference_metrics",
    "estimate_request_cost",
    "search_recent_errors",
    "list_routing_rules",
)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Runtime & logging
    app_env: AppEnv = "local"
    log_level: str = "INFO"
    log_format: LogFormat = "json"

    # Gateway server
    gateway_host: str = "0.0.0.0"
    gateway_port: int = Field(default=8000, ge=1, le=65535)
    gateway_api_key: SecretStr = Field(default=SecretStr("dev-local-key"))

    # Primary inference backend (vLLM OpenAI-compatible server)
    inference_backend: InferenceBackend = "mock"
    vllm_base_url: str = "http://localhost:8001/v1"
    vllm_model: str = "Qwen/Qwen2.5-7B-Instruct"
    vllm_api_key: SecretStr = Field(default=SecretStr(""))
    vllm_connect_timeout_s: float = Field(default=2.5, gt=0)
    vllm_ttft_timeout_s: float = Field(default=15.0, gt=0)
    vllm_request_timeout_s: float = Field(default=60.0, gt=0)
    vllm_max_retries: int = Field(default=2, ge=0, le=5)

    # Fallback cloud backend (OpenAI-compatible endpoint: Gemini or Groq)
    fallback_provider: FallbackProvider = "gemini"
    fallback_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    fallback_model: str = "gemini-2.0-flash"
    fallback_api_key: SecretStr = Field(default=SecretStr(""))
    fallback_timeout_s: float = Field(default=30.0, gt=0)
    fallback_max_retries: int = Field(default=2, ge=0, le=5)

    # Circuit breaker & routing policy
    cb_failure_threshold: int = Field(default=3, ge=1)
    cb_recovery_timeout_s: float = Field(default=30.0, gt=0)
    router_complex_token_threshold: int = Field(default=2000, ge=1)
    router_max_output_tokens: int = Field(default=1024, ge=1)
    router_max_tool_calls: int = Field(default=3, ge=0, le=10)

    # MCP bridge
    mcp_server_url: str = "http://localhost:8002/mcp"
    mcp_tool_timeout_s: float = Field(default=5.0, gt=0)
    mcp_allowed_tools: str = ",".join(DEFAULT_MCP_ALLOWED_TOOLS)

    # Metrics & observability
    use_vertex_adc: bool = False
    metrics_backend: MetricsBackend = "duckdb"
    duckdb_path: str = "data/metrics.duckdb"
    gcp_project_id: str = ""
    bigquery_dataset: str = "infer_mcp_gateway"
    otel_service_name: str = "infer-mcp-gateway"
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = Field(default=SecretStr(""))

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        level = value.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}, got {value!r}")
        return level

    @property
    def allowed_tool_names(self) -> frozenset[str]:
        """Parsed read-only MCP tool allowlist."""
        return frozenset(item.strip() for item in self.mcp_allowed_tools.split(",") if item.strip())

    @model_validator(mode="after")
    def validate_prod_requirements(self) -> "Settings":
        if self.app_env == "prod":
            api_key = self.gateway_api_key.get_secret_value()
            if not api_key or api_key == "dev-local-key":
                raise ValueError("GATEWAY_API_KEY must be set to a non-default value in prod")
            if self.metrics_backend == "bigquery" and not self.gcp_project_id:
                raise ValueError("GCP_PROJECT_ID is required when METRICS_BACKEND=bigquery in prod")
            if not self.use_vertex_adc and not self.fallback_api_key.get_secret_value():
                raise ValueError("FALLBACK_API_KEY is required in prod unless USE_VERTEX_ADC=true")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton settings instance."""
    return Settings()
