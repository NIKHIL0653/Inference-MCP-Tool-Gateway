"""Itemized token cost calculation and estimated savings vs cloud fallback."""

from dataclasses import dataclass

from gateway.domain.models import TokenUsage


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """USD pricing per 1,000,000 tokens."""

    input_per_1m_usd: float
    output_per_1m_usd: float


DEFAULT_MODEL_PRICING: dict[str, ModelPricing] = {
    "Qwen/Qwen2.5-7B-Instruct": ModelPricing(input_per_1m_usd=0.05, output_per_1m_usd=0.10),
    "meta-llama/Llama-3.2-3B-Instruct": ModelPricing(input_per_1m_usd=0.03, output_per_1m_usd=0.06),
    "gemini-2.0-flash": ModelPricing(input_per_1m_usd=0.10, output_per_1m_usd=0.40),
    "google/gemini-2.0-flash-001": ModelPricing(input_per_1m_usd=0.10, output_per_1m_usd=0.40),
    "google/gemini-2.5-flash": ModelPricing(input_per_1m_usd=0.30, output_per_1m_usd=2.50),
    "google/gemini-3.5-flash-lite": ModelPricing(input_per_1m_usd=0.10, output_per_1m_usd=0.40),
    "google/gemini-3.8-flash": ModelPricing(input_per_1m_usd=0.30, output_per_1m_usd=2.50),
    "gemini-2.5-pro": ModelPricing(input_per_1m_usd=1.25, output_per_1m_usd=5.00),
    "llama-3.3-70b-versatile": ModelPricing(input_per_1m_usd=0.59, output_per_1m_usd=0.79),
    "mock-model": ModelPricing(input_per_1m_usd=0.0, output_per_1m_usd=0.0),
}

DEFAULT_FALLBACK_PRICING = ModelPricing(input_per_1m_usd=0.10, output_per_1m_usd=0.40)


class CostCalculator:
    """Calculates itemized request cost and savings relative to a fallback model."""

    def __init__(
        self,
        pricing_table: dict[str, ModelPricing] | None = None,
        baseline_model: str = "gemini-2.0-flash",
    ) -> None:
        self._pricing = dict(DEFAULT_MODEL_PRICING if pricing_table is None else pricing_table)
        self._baseline_model = baseline_model

    def get_pricing(self, model: str) -> ModelPricing:
        return self._pricing.get(model, DEFAULT_FALLBACK_PRICING)

    def estimate_cost_usd(self, model: str, usage: TokenUsage) -> float:
        """Compute itemized USD cost rounded to 8 decimal places."""
        price = self.get_pricing(model)
        input_cost = (usage.prompt_tokens / 1_000_000) * price.input_per_1m_usd
        output_cost = (usage.completion_tokens / 1_000_000) * price.output_per_1m_usd
        return round(input_cost + output_cost, 8)

    def estimate_savings_usd(self, actual_model: str, usage: TokenUsage) -> float:
        """Return USD saved vs running the same usage on the baseline fallback model."""
        actual = self.estimate_cost_usd(actual_model, usage)
        baseline = self.estimate_cost_usd(self._baseline_model, usage)
        return round(max(0.0, baseline - actual), 8)
