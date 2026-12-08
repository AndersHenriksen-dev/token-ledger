"""The usage and cost endpoints add up, group, filter, order and page like the real API."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.lib.mock_admin.analytics import QueryError, report
from app.lib.mock_admin.company import Company

NOW = datetime(2026, 12, 8, tzinfo=UTC)
SEPTEMBER = {"starting_at": ["2026-09-01T00:00:00Z"], "ending_at": ["2026-10-01T00:00:00Z"]}


def _query(**extra: list[str]) -> dict[str, list[str]]:
    return SEPTEMBER | extra


def _september_tokens(company: Company) -> int:
    return sum(
        r.uncached_input + r.cache_read + r.cache_write_5m + r.cache_write_1h + r.output
        for r in company.records
        if r.hour.month == 9
    )


class TestUsage:
    def test_one_total_without_grouping(self, company: Company) -> None:
        body = report(company, _query(), "usage", NOW)
        (row,) = body["data"]
        assert row["usage"]["total_tokens"] == _september_tokens(company)
        assert row["starting_at"] == "2026-09-01T00:00:00Z" and row["ending_at"] == "2026-10-01T00:00:00Z"
        assert body["has_more"] is False and body["next_page"] is None

    def test_grouped_rows_add_up_to_the_total(self, company: Company) -> None:
        body = report(company, _query(**{"group_by[]": ["workspace_id", "model"], "limit": ["1000"]}), "usage", NOW)
        assert sum(row["usage"]["total_tokens"] for row in body["data"]) == _september_tokens(company)
        assert all(row["group"]["workspace_id"].startswith("wrkspc_") for row in body["data"])
        assert all(row["group"]["actor"] is None for row in body["data"])

    def test_daily_buckets(self, company: Company) -> None:
        params = _query(time_bucket_width=["1d"], order_by=["time"], order=["asc"], limit=["100"])
        days = [row["starting_at"] for row in report(company, params, "usage", NOW)["data"]]
        assert len(days) == 30 and days[0] == "2026-09-01T00:00:00Z"

    def test_actor_is_an_object(self, company: Company) -> None:
        params = _query(**{"group_by[]": ["actor"], "actor_types[]": ["user_actor"], "limit": ["1"]})
        actor = report(company, params, "usage", NOW)["data"][0]["group"]["actor"]
        assert actor["type"] == "user_actor" and actor["email_address"].endswith("@example.com")

    def test_filter_by_product(self, company: Company) -> None:
        params = _query(**{"group_by[]": ["product"], "products[]": ["messages_api"]})
        assert [row["group"]["product"] for row in report(company, params, "usage", NOW)["data"]] == ["messages_api"]

    def test_pages_cover_every_row_once(self, company: Company) -> None:
        params = _query(**{"group_by[]": ["actor"], "limit": ["7"]})
        seen = []
        while True:
            body = report(company, params, "usage", NOW)
            seen += [row["group"]["actor"]["name"] for row in body["data"]]
            if not body["has_more"]:
                break
            params = params | {"page": [body["next_page"]]}
        assert len(seen) == len(set(seen)) == len(company.users) + len(company.api_keys)

    def test_descending_by_total_tokens(self, company: Company) -> None:
        rows = report(company, _query(**{"group_by[]": ["model"]}), "usage", NOW)["data"]
        totals = [row["usage"]["total_tokens"] for row in rows]
        assert totals == sorted(totals, reverse=True)


class TestCost:
    def test_token_type_rows_add_up(self, company: Company) -> None:
        total = report(company, _query(), "cost", NOW)["data"][0]["cost"]
        split = report(company, _query(**{"group_by[]": ["token_type"]}), "cost", NOW)["data"]
        assert len(split) == 5 and all(row["cost"]["requests"] is None for row in split)
        assert {row["group"]["cost_type"] for row in split} == {"tokens"}
        assert abs(sum(Decimal(row["cost"]["amount"]) for row in split) - Decimal(total["amount"])) < Decimal("0.01")
        assert total["currency"] == "USD" and total["requests"] > 0

    def test_amount_is_cents_with_six_places(self, company: Company) -> None:
        amount = report(company, _query(), "cost", NOW)["data"][0]["cost"]["amount"]
        assert len(amount.split(".")[1]) == 6
        assert 100_000 < Decimal(amount) < 1_000_000  # 1,000 to 10,000 USD for the month, in cents


class TestRejects:
    @pytest.mark.parametrize(
        ("params", "message"),
        [
            ({"starting_at": ["2026-09-01T00:00:00Z"], "time_bucket_width": ["1d"]}, "ending_at is required"),
            ({"starting_at": ["2026-09-01T00:00:00Z"], "ending_at": ["2026-11-01T00:00:00Z"]}, "31 days"),
            (_query(time_bucket_width=["1m"]), "24 hours"),
            ({"starting_at": ["2026-09-01T00:00:00"]}, "starting_at"),
            (
                _query(**{"group_by[]": ["model", "actor", "product", "speed", "workspace_id", "api_key_id"]}),
                "at most 5",
            ),
            (_query(**{"group_by[]": ["token_type"]}), "not a usage dimension"),
            (_query(order_by=["amount"]), "order_by"),
            (_query(limit=["1001"]), "limit"),
            (_query(page=["page_nonsense"]), "page"),
            (_query(agent_ids=["agent_1"]), "agent_ids"),
            ({"starting_at": ["2026-09-01T10:10:00Z"], "ending_at": ["2026-09-01T10:50:00Z"]}, "empty"),
        ],
    )
    def test_bad_query(self, company: Company, params: dict[str, list[str]], message: str) -> None:
        with pytest.raises(QueryError, match=message):
            report(company, params, "usage", NOW)

    def test_cursor_from_another_query(self, company: Company) -> None:
        body = report(company, _query(**{"group_by[]": ["actor"], "limit": ["2"]}), "usage", NOW)
        with pytest.raises(QueryError, match="stay as they were"):
            report(
                company, _query(**{"group_by[]": ["model"], "limit": ["2"], "page": [body["next_page"]]}), "usage", NOW
            )
