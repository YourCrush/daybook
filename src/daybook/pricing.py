"""Rough Claude prices, for showing what something will cost before it runs.

Dollars per million tokens (input, output), standard rates on the Claude API.
These are estimates for the user's benefit, not billing: check the Claude
Console for actual charges. Update when prices change.
"""

from __future__ import annotations

PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def estimate_usd(
    model: str, input_tokens: int, output_tokens: tuple[int, int]
) -> tuple[float | None, float | None]:
    """A (low, high) cost range for one request, or (None, None) for an unknown model.

    The output range allows for thinking, which is billed as output."""
    price = PRICES.get(model)
    if price is None:
        return None, None
    per_in, per_out = price[0] / 1e6, price[1] / 1e6
    base = input_tokens * per_in
    return round(base + output_tokens[0] * per_out, 4), round(base + output_tokens[1] * per_out, 4)
