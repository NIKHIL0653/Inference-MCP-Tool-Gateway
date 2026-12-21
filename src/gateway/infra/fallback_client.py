"""Cloud fallback LLM adapter (Gemini / Groq / Vertex AI via OpenAI-compatible HTTP API)."""

from collections.abc import Callable

import httpx

from gateway.domain.cost import CostCalculator
from gateway.domain.models import BackendName
from gateway.infra.vllm_client import VLLMClient


class FallbackLLMClient(VLLMClient):
    """OpenAI-compatible fallback client targeting Gemini, Groq, or Vertex AI."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout_s: float = 30.0,
        max_retries: int = 2,
        cost_calculator: CostCalculator | None = None,
        http_client: httpx.AsyncClient | None = None,
        auth_token_provider: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url,
            model=model,
            api_key=api_key,
            backend_name=BackendName.FALLBACK,
            connect_timeout_s=min(5.0, timeout_s),
            request_timeout_s=timeout_s,
            ttft_timeout_s=timeout_s,
            max_retries=max_retries,
            cost_calculator=cost_calculator,
            http_client=http_client,
            auth_token_provider=auth_token_provider,
        )
