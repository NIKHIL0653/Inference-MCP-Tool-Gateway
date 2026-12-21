"""OpenTelemetry and optional Langfuse tracing helpers."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Span, Tracer

from gateway.config import Settings
from gateway.infra.logging import get_logger

logger = get_logger(__name__)

_configured_tracer: Tracer | None = None


def configure_telemetry(settings: Settings) -> Tracer:
    """Initialize OpenTelemetry TracerProvider once and return the gateway tracer."""
    global _configured_tracer
    if _configured_tracer is not None:
        return _configured_tracer

    resource = Resource.create(
        {
            "service.name": settings.otel_service_name,
            "deployment.environment": settings.app_env,
        }
    )
    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)
    _configured_tracer = trace.get_tracer(settings.otel_service_name)
    logger.info("telemetry_configured", service_name=settings.otel_service_name)
    return _configured_tracer


def get_tracer(service_name: str = "infer-mcp-gateway") -> Tracer:
    """Return configured tracer or default OpenTelemetry tracer."""
    if _configured_tracer is not None:
        return _configured_tracer
    return trace.get_tracer(service_name)


@contextmanager
def start_span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,  # Any: OTel attribute primitives
) -> Iterator[Span]:
    """Create a child OpenTelemetry span with safe attribute coercion."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        yield span


class LangfuseTracker:
    """Optional Langfuse wrapper that degrades cleanly to a no-op when unconfigured."""

    def __init__(self, settings: Settings) -> None:
        self._client: Any = None  # Any: optional Langfuse SDK instance
        secret = settings.langfuse_secret_key.get_secret_value()
        if settings.langfuse_public_key and secret:
            try:
                from langfuse import Langfuse

                if settings.langfuse_host:
                    self._client = Langfuse(
                        public_key=settings.langfuse_public_key,
                        secret_key=secret,
                        host=settings.langfuse_host,
                    )
                else:
                    self._client = Langfuse(
                        public_key=settings.langfuse_public_key,
                        secret_key=secret,
                    )
                logger.info("langfuse_enabled", host=settings.langfuse_host or "cloud")
            except Exception as exc:
                logger.warning("langfuse_init_failed", error=str(exc))
                self._client = None

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def record_generation(
        self,
        *,
        request_id: str,
        model: str,
        backend: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: float,
        metadata: dict[str, Any] | None = None,  # Any: arbitrary trace metadata
    ) -> None:
        """Emit a generation event to Langfuse if enabled."""
        if self._client is None:
            return
        try:
            self._client.trace(
                id=request_id,
                name="gateway_inference",
                metadata={"backend": backend, "latency_ms": latency_ms, **(metadata or {})},
            ).generation(
                name=f"{backend}:{model}",
                model=model,
                usage={"input": prompt_tokens, "output": completion_tokens},
            )
        except Exception as exc:
            logger.warning("langfuse_emit_failed", request_id=request_id, error=str(exc))
