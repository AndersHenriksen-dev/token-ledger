"""API list prices per model, and the cost of one API call at those prices.

This is what the work would have cost on the API, the same estimate Claude Code's own telemetry
reports. On a subscription it is not what was paid.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.lib.shared.settings import Strict, config_for
from app.lib.transcripts.parse import ApiCall

PER_MILLION = 1_000_000


class Rates(Strict):
    """USD per million tokens, one rate per token type."""

    input: float
    output: float
    cache_read: float
    cache_write_5m: float
    cache_write_1h: float


class LongContext(Rates):
    """The rates for a request whose prompt is longer than `above_tokens`."""

    above_tokens: int


class ModelPrice(Rates):
    """A model's standard rates, plus the variants that change them."""

    fast_multiplier: float = 1.0
    long_context: LongContext | None = None


class PriceTable(Strict):
    """Every priced model, keyed by the model id prefix it matches."""

    models: dict[str, ModelPrice]


PRICES = config_for(__name__, PriceTable)


@dataclass(frozen=True, slots=True)
class PricedCall:
    """The price key an API call matched, and its cost. Both are None for a model with no price."""

    price_key: str | None
    cost_usd: float | None


def price_key(model: str, table: PriceTable) -> str | None:
    """The longest price key the model id starts with, so `claude-opus-4-5-20251101` finds `claude-opus-4-5`."""
    matches = [key for key in table.models if model.startswith(key)]
    return max(matches, key=len, default=None)


def _rates_for(call: ApiCall, price: ModelPrice) -> Rates:
    prompt = call.input_tokens + call.cache_read_tokens + call.cache_write_5m_tokens + call.cache_write_1h_tokens
    if price.long_context is not None and prompt > price.long_context.above_tokens:
        return price.long_context
    return price


def cost_of(call: ApiCall, price: ModelPrice) -> float:
    """What one API call costs at list price, in USD."""
    rates = _rates_for(call, price)
    dollars = (
        call.input_tokens * rates.input
        + call.output_tokens * rates.output
        + call.cache_read_tokens * rates.cache_read
        + call.cache_write_5m_tokens * rates.cache_write_5m
        + call.cache_write_1h_tokens * rates.cache_write_1h
    ) / PER_MILLION
    return dollars * (price.fast_multiplier if call.speed == "fast" else 1.0)


def price_call(call: ApiCall, table: PriceTable = PRICES) -> PricedCall:
    """Find the call's price and cost it, or mark it unpriced when no key matches its model."""
    key = price_key(call.model, table)
    if key is None:
        return PricedCall(None, None)
    return PricedCall(key, cost_of(call, table.models[key]))
