"""Unit tests for CostCalculator itemized pricing and savings."""

from gateway.domain import CostCalculator, TokenUsage


def test_token_usage_total_tokens() -> None:
    usage = TokenUsage(prompt_tokens=120, completion_tokens=80)
    assert usage.total_tokens == 200


def test_cost_and_savings_calculation() -> None:
    calc = CostCalculator(baseline_model="gemini-2.0-flash")
    usage = TokenUsage(prompt_tokens=1_000_000, completion_tokens=1_000_000)

    vllm_cost = calc.estimate_cost_usd("Qwen/Qwen2.5-7B-Instruct", usage)
    gemini_cost = calc.estimate_cost_usd("gemini-2.0-flash", usage)
    savings = calc.estimate_savings_usd("Qwen/Qwen2.5-7B-Instruct", usage)

    assert vllm_cost == 0.15
    assert gemini_cost == 0.50
    assert savings == 0.35


def test_unknown_model_uses_default_fallback_pricing() -> None:
    calc = CostCalculator()
    usage = TokenUsage(prompt_tokens=100_000, completion_tokens=100_000)
    assert calc.estimate_cost_usd("unknown-model", usage) == 0.05


def test_savings_never_negative() -> None:
    calc = CostCalculator(baseline_model="gemini-2.0-flash")
    usage = TokenUsage(prompt_tokens=100_000, completion_tokens=100_000)
    assert calc.estimate_savings_usd("gemini-2.5-pro", usage) == 0.0
