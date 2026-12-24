"""INR token pricing table and cost accounting helpers."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict

_MILLION = Decimal("1000000")
_QUANTIZE_INR = Decimal("0.000001")


@dataclass(frozen=True)
class ModelPricing:
    """Cost in INR per 1,000,000 input and output tokens."""

    input_inr_per_1m: Decimal
    output_inr_per_1m: Decimal


# Reference list prices converted to INR (~84 INR/USD) per 1M tokens.
# Free-tier calls still record shadow list-price INR for realistic budget enforcement.
MODEL_PRICING_INR: Dict[str, ModelPricing] = {
    # Groq (active Dec 2026 models + legacy entries)
    "openai/gpt-oss-20b": ModelPricing(
        input_inr_per_1m=Decimal("6.30"),   # ~$0.075 / 1M
        output_inr_per_1m=Decimal("25.20"), # ~$0.30 / 1M
    ),
    "openai/gpt-oss-120b": ModelPricing(
        input_inr_per_1m=Decimal("12.60"),  # ~$0.15 / 1M
        output_inr_per_1m=Decimal("50.40"), # ~$0.60 / 1M
    ),
    "llama-3.1-8b-instant": ModelPricing(
        input_inr_per_1m=Decimal("4.20"),   # ~$0.05 / 1M
        output_inr_per_1m=Decimal("6.72"),  # ~$0.08 / 1M
    ),
    "llama-3.3-70b-versatile": ModelPricing(
        input_inr_per_1m=Decimal("49.56"),  # ~$0.59 / 1M
        output_inr_per_1m=Decimal("66.36"), # ~$0.79 / 1M
    ),
    # Google Gemini (active Dec 2026 models + legacy entries)
    "gemini-3.5-flash-lite": ModelPricing(
        input_inr_per_1m=Decimal("8.40"),   # ~$0.10 / 1M
        output_inr_per_1m=Decimal("33.60"), # ~$0.40 / 1M
    ),
    "gemini-2.5-flash": ModelPricing(
        input_inr_per_1m=Decimal("25.20"),   # ~$0.30 / 1M
        output_inr_per_1m=Decimal("210.00"), # ~$2.50 / 1M
    ),
    "gemini-2.5-pro": ModelPricing(
        input_inr_per_1m=Decimal("105.00"),  # ~$1.25 / 1M
        output_inr_per_1m=Decimal("840.00"), # ~$10.00 / 1M
    ),
    "gemini-embedding-001": ModelPricing(
        input_inr_per_1m=Decimal("12.60"),   # ~$0.15 / 1M
        output_inr_per_1m=Decimal("0.00"),
    ),
}

_DEFAULT_PRICING = ModelPricing(
    input_inr_per_1m=Decimal("25.20"),
    output_inr_per_1m=Decimal("100.80"),
)


def get_model_pricing(model: str) -> ModelPricing:
    """Return INR pricing per 1M tokens for a given model name."""
    key = (model or "").strip().lower()
    if key in MODEL_PRICING_INR:
        return MODEL_PRICING_INR[key]
    return _DEFAULT_PRICING


def calculate_cost_inr(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> Decimal:
    """Compute exact INR cost rounded to 6 decimal places."""
    pricing = get_model_pricing(model)
    safe_prompt = max(0, int(prompt_tokens or 0))
    safe_completion = max(0, int(completion_tokens or 0))
    cost = (
        (Decimal(safe_prompt) * pricing.input_inr_per_1m)
        + (Decimal(safe_completion) * pricing.output_inr_per_1m)
    ) / _MILLION
    return cost.quantize(_QUANTIZE_INR, rounding=ROUND_HALF_UP)
