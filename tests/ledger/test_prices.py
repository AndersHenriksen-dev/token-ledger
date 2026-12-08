"""Tests for pricing: which price a model gets, and what a call costs."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.lib.ledger.prices import PRICES, ModelPrice, PriceTable, cost_of, price_call, price_key
from app.lib.transcripts.parse import ApiCall


def call(model: str = "m", speed: str | None = None, **tokens: int) -> ApiCall:
    counts = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0}
    counts |= {"cache_write_5m_tokens": 0, "cache_write_1h_tokens": 0} | tokens
    return ApiCall("id", "s", None, datetime(2026, 1, 1), model, False, None, speed, **counts)


PRICE = ModelPrice(input=1, output=2, cache_read=0.1, cache_write_5m=1.25, cache_write_1h=2)


class TestPriceKey:
    def test_takes_the_longest_matching_prefix(self) -> None:
        assert price_key("claude-opus-4-5-20251101", PRICES) == "claude-opus-4-5"
        assert price_key("claude-opus-4-20250514", PRICES) == "claude-opus-4"
        assert price_key("claude-sonnet-4-6", PRICES) == "claude-sonnet-4-6"

    def test_returns_none_for_an_unknown_model(self) -> None:
        assert price_key("claude-future-9", PRICES) is None

    def test_shipped_cache_write_rates_follow_the_multipliers(self) -> None:
        for price in PRICES.models.values():
            assert price.cache_write_5m == pytest.approx(price.input * 1.25)
            assert price.cache_write_1h == pytest.approx(price.input * 2)


class TestCostOf:
    def test_adds_every_token_type(self) -> None:
        tokens = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_tokens": 1_000_000}
        tokens |= {"cache_write_5m_tokens": 1_000_000, "cache_write_1h_tokens": 1_000_000}
        assert cost_of(call(**tokens), PRICE) == pytest.approx(1 + 2 + 0.1 + 1.25 + 2)

    def test_applies_fast_mode(self) -> None:
        price = PRICE.model_copy(update={"fast_multiplier": 2.0})
        assert cost_of(call(speed="fast", output_tokens=1_000_000), price) == pytest.approx(4)

    def test_switches_to_long_context_rates_above_the_threshold(self) -> None:
        price = PRICES.models["claude-haiku-5-5"]
        assert cost_of(call(input_tokens=100_000), price) == pytest.approx(0.01)
        assert cost_of(call(input_tokens=100_001), price) == pytest.approx(100_001 * 0.5 / 1e6)


class TestPriceCall:
    def test_leaves_an_unknown_model_unpriced(self) -> None:
        priced = price_call(call(model="x"), PriceTable(models={"claude": PRICE}))
        assert (priced.price_key, priced.cost_usd) == (None, None)
