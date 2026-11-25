from __future__ import annotations

from decimal import Decimal

# USD per 1M tokens: (input, output). List prices; update when OpenAI changes them.
# These are ESTIMATES for accounting, not billing records.
OPENAI_PRICES_PER_MILLION: dict[str, tuple[Decimal, Decimal]] = {
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "gpt-4o": (Decimal("2.50"), Decimal("10.00")),
}

_MILLION = Decimal(1_000_000)


def _lookup(model: str) -> tuple[Decimal, Decimal] | None:
    if model in OPENAI_PRICES_PER_MILLION:
        return OPENAI_PRICES_PER_MILLION[model]
    # API responses report dated snapshots such as "gpt-4o-mini-2024-07-18"; match the longest
    # known family name so "gpt-4o-mini-..." never resolves to "gpt-4o".
    for known in sorted(OPENAI_PRICES_PER_MILLION, key=len, reverse=True):
        if model.startswith(known + "-"):
            return OPENAI_PRICES_PER_MILLION[known]
    return None


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> Decimal | None:
    """Estimated cost in USD, or None when the model has no known price."""
    prices = _lookup(model)
    if prices is None:
        return None
    input_price, output_price = prices
    return (input_price * prompt_tokens + output_price * completion_tokens) / _MILLION
