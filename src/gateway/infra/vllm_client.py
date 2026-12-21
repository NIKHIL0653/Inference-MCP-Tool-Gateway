"""Async OpenAI-compatible inference client used by vLLM and mock_vllm."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from gateway.domain.cost import CostCalculator
from gateway.domain.exceptions import BackendUnavailableError, InferenceTimeoutError
from gateway.domain.models import (
    BackendName,
    ChatCompletionRequest,
    ChatCompletionResponse,
    StreamChunk,
    TokenUsage,
)
from gateway.infra.logging import get_logger

logger = get_logger(__name__)


class _TransientUpstreamError(Exception):
    """Internal marker for retryable 429/5xx/network failures."""


class VLLMClient:
    """Async OpenAI-compatible client with TTFT timing, retries, and stream cleanup."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        backend_name: BackendName = BackendName.VLLM,
        connect_timeout_s: float = 2.5,
        request_timeout_s: float = 60.0,
        ttft_timeout_s: float = 15.0,
        max_retries: int = 2,
        cost_calculator: CostCalculator | None = None,
        http_client: httpx.AsyncClient | None = None,
        auth_token_provider: Callable[[], str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._auth_token_provider = auth_token_provider
        self._name = backend_name
        self._ttft_timeout_s = ttft_timeout_s
        self._max_retries = max_retries
        self._cost_calculator = cost_calculator or CostCalculator()
        self._timeout = httpx.Timeout(
            timeout=request_timeout_s,
            connect=connect_timeout_s,
            read=request_timeout_s,
            write=request_timeout_s,
        )
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def name(self) -> BackendName:
        return self._name

    @property
    def model(self) -> str:
        return self._model

    def _headers(self, request_id: str, token: str | None = None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "X-Request-ID": request_id,
        }
        resolved = (
            token
            if token is not None
            else (self._auth_token_provider() if self._auth_token_provider else self._api_key)
        )
        if resolved:
            headers["Authorization"] = f"Bearer {resolved}"
        return headers

    async def _async_headers(self, request_id: str) -> dict[str, str]:
        """Build request headers without blocking the asyncio loop on token refresh."""
        token = (
            await asyncio.to_thread(self._auth_token_provider)
            if self._auth_token_provider
            else self._api_key
        )
        return self._headers(request_id, token=token)

    def _build_payload(
        self,
        request: ChatCompletionRequest,
        *,
        stream: bool,
    ) -> dict[str, Any]:  # Any: OpenAI-compatible JSON payload
        return {
            "model": request.model or self._model,
            "messages": [msg.model_dump(exclude_none=True) for msg in request.messages],
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "stream": stream,
        }

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
        route_reason: str,
    ) -> ChatCompletionResponse:
        """Execute a non-streaming completion with bounded exponential backoff retries."""
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, stream=False)
        start = time.perf_counter()

        try:
            response = await self._post_with_retry(url, payload, request_id)
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"{self._name.value} request timed out",
                details={"backend": self._name.value, "model": self._model},
            ) from exc
        except (_TransientUpstreamError, httpx.HTTPError) as exc:
            raise BackendUnavailableError(
                f"{self._name.value} backend unavailable",
                details={"backend": self._name.value, "error": str(exc)},
            ) from exc

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        body = response.json()
        choices = body.get("choices") or []
        content = str(choices[0].get("message", {}).get("content", "")) if choices else ""
        usage_raw = body.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", request.estimate_prompt_tokens())),
            completion_tokens=int(usage_raw.get("completion_tokens", max(1, len(content) // 4))),
        )
        model_used = str(body.get("model") or self._model)
        cost_usd = self._cost_calculator.estimate_cost_usd(model_used, usage)

        return ChatCompletionResponse(
            id=str(body.get("id") or f"chatcmpl-{request_id}"),
            model=model_used,
            backend=self._name,
            content=content,
            usage=usage,
            ttft_ms=latency_ms,
            latency_ms=latency_ms,
            estimated_cost_usd=cost_usd,
            route_reason=route_reason,
        )

    async def _post_with_retry(
        self,
        url: str,
        payload: dict[str, Any],  # Any: OpenAI-compatible JSON payload
        request_id: str,
    ) -> httpx.Response:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(multiplier=0.05, min=0.05, max=1.0),
            retry=retry_if_exception_type((_TransientUpstreamError, httpx.ConnectError)),
            reraise=True,
        ):
            with attempt:
                headers = await self._async_headers(request_id)
                response = await self._client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    raise _TransientUpstreamError(f"upstream HTTP {response.status_code}")
                if response.status_code >= 400:
                    raise BackendUnavailableError(
                        f"{self._name.value} rejected request (HTTP {response.status_code})",
                        status_code=response.status_code,
                        details={"backend": self._name.value},
                    )
                return response
        raise BackendUnavailableError(f"{self._name.value} exhausted retries")  # pragma: no cover

    async def stream(
        self,
        request: ChatCompletionRequest,
        *,
        request_id: str,
    ) -> AsyncIterator[StreamChunk]:
        """Yield normalized SSE stream chunks, ensuring upstream stream closure on cancel."""
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, stream=True)
        headers = await self._async_headers(request_id)
        model_name = request.model or self._model

        try:
            async with self._client.stream(
                "POST",
                url,
                json=payload,
                headers=headers,
                timeout=self._timeout,
            ) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    raise BackendUnavailableError(
                        f"{self._name.value} stream returned HTTP {response.status_code}",
                        details={"backend": self._name.value},
                    )
                if response.status_code >= 400:
                    raise BackendUnavailableError(
                        f"{self._name.value} rejected stream (HTTP {response.status_code})",
                        status_code=response.status_code,
                        details={"backend": self._name.value},
                    )

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        break
                    chunk = self._parse_sse_chunk(data, request_id=request_id, model=model_name)
                    if chunk is not None:
                        yield chunk
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"{self._name.value} stream timed out",
                details={"backend": self._name.value},
            ) from exc
        except httpx.HTTPError as exc:
            raise BackendUnavailableError(
                f"{self._name.value} stream connection failed",
                details={"backend": self._name.value, "error": str(exc)},
            ) from exc

    def _parse_sse_chunk(
        self,
        raw_data: str,
        *,
        request_id: str,
        model: str,
    ) -> StreamChunk | None:
        try:
            parsed = json.loads(raw_data)
        except json.JSONDecodeError:
            logger.warning("sse_invalid_json_skipped", request_id=request_id)
            return None

        choices = parsed.get("choices") or []
        if not choices:
            return None
        choice = choices[0]
        delta_content = str(choice.get("delta", {}).get("content") or "")
        finish_reason = choice.get("finish_reason")
        usage_raw = parsed.get("usage")
        usage = (
            TokenUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
                completion_tokens=int(usage_raw.get("completion_tokens", 0)),
            )
            if isinstance(usage_raw, dict)
            else None
        )
        return StreamChunk(
            id=str(parsed.get("id") or f"chatcmpl-{request_id}"),
            model=str(parsed.get("model") or model),
            backend=self._name,
            delta=delta_content,
            finish_reason=str(finish_reason) if finish_reason is not None else None,
            usage=usage,
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()
