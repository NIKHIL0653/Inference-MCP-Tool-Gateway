"""Hermetic Tier 1 eval gate checking routing, cost math, and policy guardrails."""

import argparse
import sys

from gateway.domain import (
    BackendName,
    BudgetExceededError,
    ChatCompletionRequest,
    ChatMessage,
    CircuitState,
    CostCalculator,
    RouterPolicy,
    TokenUsage,
    ToolCallPolicy,
    ToolPolicyError,
)


def run_dry_run_eval() -> tuple[int, list[str]]:
    """Run deterministic routing/cost/guardrail assertions without network or GPU."""
    failures: list[str] = []
    checks = 0

    router = RouterPolicy(
        primary_backend=BackendName.VLLM,
        primary_model="Qwen/Qwen2.5-7B-Instruct",
        fallback_model="gemini-2.0-flash",
        complex_token_threshold=100,
        tight_latency_sla_ms=1000,
    )

    # 1. Routing accuracy cases
    routing_cases = [
        ("short normal prompt", CircuitState.CLOSED, None, None, BackendName.VLLM),
        ("circuit open fails over", CircuitState.OPEN, None, None, BackendName.FALLBACK),
        ("high complexity hint", CircuitState.CLOSED, "high", None, BackendName.FALLBACK),
        ("tight latency sla", CircuitState.CLOSED, None, 500, BackendName.FALLBACK),
        ("x" * 600, CircuitState.CLOSED, None, None, BackendName.FALLBACK),
    ]
    for content, state, hint, sla, expected_backend in routing_cases:
        checks += 1
        req = ChatCompletionRequest(
            messages=[ChatMessage(role="user", content=content)],
            complexity_hint=hint,  # type: ignore[arg-type]
            latency_sla_ms=sla,
        )
        decision = router.select_backend(req, circuit_state=state)
        if decision.backend is not expected_backend:
            failures.append(
                f"routing mismatch for {content[:24]!r}: "
                f"expected {expected_backend.value}, got {decision.backend.value}"
            )

    # 2. Cost calculation sanity
    checks += 1
    calc = CostCalculator(baseline_model="gemini-2.0-flash")
    usage = TokenUsage(prompt_tokens=1_000_000, completion_tokens=1_000_000)
    if calc.estimate_cost_usd("Qwen/Qwen2.5-7B-Instruct", usage) != 0.15:
        failures.append("cost mismatch for Qwen2.5-7B-Instruct")

    # 3. Negative guardrail cases (allowlist denial + budget caps)
    policy = ToolCallPolicy(
        allowed_tools=["get_model_health", "query_inference_metrics"],
        max_tool_calls=2,
        max_output_tokens=512,
    )

    checks += 1
    try:
        policy.validate_tool_call("exec_shell")
        failures.append("guardrail failed: disallowed tool exec_shell was allowed")
    except ToolPolicyError:
        pass

    checks += 1
    try:
        policy.validate_tool_call("get_model_health", calls_so_far=2)
        failures.append("guardrail failed: exceeded tool budget was allowed")
    except BudgetExceededError:
        pass

    checks += 1
    try:
        policy.validate_output_tokens(1024)
        failures.append("guardrail failed: exceeded output token cap was allowed")
    except BudgetExceededError:
        pass

    return checks, failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Run infer-mcp-gateway eval gate")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run deterministic hermetic checks (no GPU or network required)",
    )
    args = parser.parse_args()

    if not args.dry_run:
        sys.stderr.write("Use --dry-run for hermetic CI checks, or run benchmarks/run_bench.py.\n")
        return 2

    checks, failures = run_dry_run_eval()
    if failures:
        for item in failures:
            sys.stderr.write(f"FAIL: {item}\n")
        return 1

    sys.stdout.write(f"eval_gate --dry-run: {checks}/{checks} checks passed\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
