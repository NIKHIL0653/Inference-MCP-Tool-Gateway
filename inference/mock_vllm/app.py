"""Lightweight OpenAI-compatible mock vLLM server for GPU-free CI and local dev."""

import asyncio
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="mock-vllm", version="0.1.0")


class MockState:
    """Mutable runtime switches for chaos/fallback demos."""

    def __init__(self) -> None:
        self.fail_mode: bool = os.getenv("MOCK_VLLM_FAIL", "false").lower() == "true"
        self.ttft_delay_ms: int = int(os.getenv("MOCK_VLLM_TTFT_MS", "20"))
        self.model: str = os.getenv("MOCK_VLLM_MODEL", "Qwen/Qwen2.5-7B-Instruct")


state = MockState()


class MockChatRequest(BaseModel):
    model: str | None = None
    messages: list[dict[str, Any]] = Field(min_length=1)  # Any: OpenAI message objects
    max_tokens: int = 256
    temperature: float = 0.2
    stream: bool = False


class ChaosToggleRequest(BaseModel):
    fail_mode: bool
    ttft_delay_ms: int = Field(default=20, ge=0, le=30_000)


@app.get("/healthz")
async def healthz() -> dict[str, str | bool]:
    return {"status": "ok", "fail_mode": state.fail_mode, "model": state.model}


@app.post("/admin/chaos")
async def set_chaos(payload: ChaosToggleRequest) -> dict[str, bool | int]:
    """Toggle simulated 503 outage or TTFT latency during fallback demos."""
    state.fail_mode = payload.fail_mode
    state.ttft_delay_ms = payload.ttft_delay_ms
    return {"fail_mode": state.fail_mode, "ttft_delay_ms": state.ttft_delay_ms}


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(payload: MockChatRequest) -> dict[str, Any] | StreamingResponse:
    if state.fail_mode:
        raise HTTPException(status_code=503, detail="Simulated vLLM cold-start outage")

    model_name = payload.model or state.model
    user_text = str(payload.messages[-1].get("content", ""))
    reply_text = f"[mock-vllm] Echo: {user_text}"
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    prompt_tokens = max(1, sum(len(str(m.get("content", ""))) for m in payload.messages) // 4)
    completion_tokens = max(1, len(reply_text) // 4)

    if payload.stream:
        return StreamingResponse(
            _stream_tokens(completion_id, model_name, reply_text, prompt_tokens, completion_tokens),
            media_type="text/event-stream",
        )

    if state.ttft_delay_ms > 0:
        await asyncio.sleep(state.ttft_delay_ms / 1000)

    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply_text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


async def _stream_tokens(
    completion_id: str,
    model_name: str,
    reply_text: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> AsyncIterator[str]:
    if state.ttft_delay_ms > 0:
        await asyncio.sleep(state.ttft_delay_ms / 1000)

    words = reply_text.split(" ")
    for idx, word in enumerate(words):
        delta = word if idx == 0 else f" {word}"
        chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model_name,
            "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}],
        }
        yield f"data: {json.dumps(chunk)}\n\n"
        await asyncio.sleep(0.005)

    final_chunk = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model_name,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
    yield f"data: {json.dumps(final_chunk)}\n\n"
    yield "data: [DONE]\n\n"
