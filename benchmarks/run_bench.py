"""Async httpx concurrency benchmark harness measuring TTFT, p50/p95 latency, and tok/s."""

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

SAMPLE_PROMPTS = [
    "Summarize the difference between continuous batching and static batching in 3 bullets.",
    "Why does prefix caching reduce TTFT for repeated system prompts?",
    "List 3 production metrics every LLM inference gateway should track.",
    "Explain circuit breaker OPEN, HALF_OPEN, and CLOSED states in 2 sentences.",
]


@dataclass(frozen=True)
class RequestResult:
    ok: bool
    ttft_ms: float
    latency_ms: float
    completion_tokens: int
    status_code: int
    error: str | None = None


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((p / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


async def _run_single(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    prompt: str,
    max_tokens: int,
) -> RequestResult:
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "stream": True,
    }
    start = time.perf_counter()
    ttft_ms: float | None = None
    completion_chars = 0

    try:
        async with client.stream("POST", url, json=payload, headers=headers) as resp:
            if resp.status_code != 200:
                latency = round((time.perf_counter() - start) * 1000, 2)
                return RequestResult(
                    False, 0.0, latency, 0, resp.status_code, f"HTTP {resp.status_code}"
                )

            current_event = "message"
            stream_error: str | None = None
            async for line in resp.aiter_lines():
                if line.startswith("event:"):
                    current_event = line.removeprefix("event:").strip()
                    continue
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    break
                if current_event == "error":
                    stream_error = data
                    break
                try:
                    parsed = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = str(parsed.get("delta") or "")
                if ttft_ms is None and delta:
                    ttft_ms = round((time.perf_counter() - start) * 1000, 2)
                completion_chars += len(delta)

        latency = round((time.perf_counter() - start) * 1000, 2)
        if stream_error is not None:
            return RequestResult(False, 0.0, latency, 0, 200, f"stream error: {stream_error}")
        if completion_chars == 0:
            return RequestResult(False, 0.0, latency, 0, 200, "empty SSE response")
        return RequestResult(
            ok=True,
            ttft_ms=ttft_ms if ttft_ms is not None else latency,
            latency_ms=latency,
            completion_tokens=max(1, completion_chars // 4),
            status_code=200,
        )
    except httpx.HTTPError as exc:
        latency = round((time.perf_counter() - start) * 1000, 2)
        return RequestResult(False, 0.0, latency, 0, 0, str(exc))


async def run_benchmark(
    *,
    base_url: str,
    api_key: str,
    concurrency: int,
    total_requests: int,
    max_tokens: int,
    timeout_s: float,
) -> dict[str, object]:
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    sem = asyncio.Semaphore(concurrency)

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        wall_start = time.perf_counter()

        async def _worker(index: int) -> RequestResult:
            prompt = SAMPLE_PROMPTS[index % len(SAMPLE_PROMPTS)]
            async with sem:
                return await _run_single(client, url, headers, prompt, max_tokens)

        results = await asyncio.gather(*[_worker(i) for i in range(total_requests)])
        wall_s = max(0.001, time.perf_counter() - wall_start)

    ok_results = [r for r in results if r.ok]
    ttfts = [r.ttft_ms for r in ok_results]
    latencies = [r.latency_ms for r in ok_results]
    total_tokens = sum(r.completion_tokens for r in ok_results)

    return {
        "base_url": base_url,
        "concurrency": concurrency,
        "total_requests": total_requests,
        "succeeded": len(ok_results),
        "failed": total_requests - len(ok_results),
        "error_rate_pct": round(
            ((total_requests - len(ok_results)) / max(1, total_requests)) * 100, 2
        ),
        "ttft_p50_ms": _percentile(ttfts, 50),
        "ttft_p95_ms": _percentile(ttfts, 95),
        "latency_p50_ms": _percentile(latencies, 50),
        "latency_p95_ms": _percentile(latencies, 95),
        "avg_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
        "throughput_tok_per_s": round(total_tokens / wall_s, 2),
        "wall_time_s": round(wall_s, 2),
        "raw": [asdict(r) for r in results],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark infer-mcp-gateway live endpoint")
    parser.add_argument(
        "--base-url", required=True, help="Gateway URL (e.g. https://gateway-...run.app)"
    )
    parser.add_argument("--api-key", required=True, help="Bearer API key for the gateway")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--max-tokens", type=int, default=128)
    parser.add_argument("--timeout-s", type=float, default=60.0)
    parser.add_argument("--output", default="benchmarks/results.json")
    args = parser.parse_args()

    summary = asyncio.run(
        run_benchmark(
            base_url=args.base_url,
            api_key=args.api_key,
            concurrency=args.concurrency,
            total_requests=args.requests,
            max_tokens=args.max_tokens,
            timeout_s=args.timeout_s,
        )
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    printable = {k: v for k, v in summary.items() if k != "raw"}
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
