"""The admin and company tables: one load of the mock, then what the dashboard relies on."""

from __future__ import annotations

from datetime import date, datetime

import duckdb
import pytest

from app.lib.admin.client import UsageRow, connect, read_company
from app.lib.admin.store import COMPANY_BUDGETS_SQL, cents_to_usd, priced_usd, write_company
from app.lib.ledger.prices import PRICES

LOADED_AT = datetime(2026, 12, 9, 12, 0)


@pytest.fixture(scope="module")
def con(mock_url: str) -> duckdb.DuckDBPyConnection:
    # Half of November: Growth's planted spike (2 to 11 November) is inside, so the projection overruns.
    data = read_company(connect("mock"), date(2026, 11, 1), date(2026, 11, 16))
    con = duckdb.connect()
    write_company(con, data, LOADED_AT)
    return con


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[object, ...]:
    row = con.execute(sql).fetchone()
    assert row is not None
    return row


class TestCents:
    def test_cents_string_becomes_dollars(self) -> None:
        assert cents_to_usd("12345.678900") == pytest.approx(123.456789)
        assert cents_to_usd(None) is None


class TestCompanyDaily:
    def test_cost_matches_the_cost_endpoint(self, con: duckdb.DuckDBPyConnection) -> None:
        daily, raw = _one(
            con, "SELECT (SELECT sum(cost_usd) FROM company_daily), (SELECT sum(cost_usd) FROM admin_cost)"
        )
        assert daily == pytest.approx(raw) and float(str(daily)) > 0

    def test_usage_and_cost_rows_join_into_one(self, con: duckdb.DuckDBPyConnection) -> None:
        (rows,) = _one(con, "SELECT count(*) FROM company_daily")
        (usage_rows,) = _one(con, "SELECT count(*) FROM admin_usage")
        assert rows == usage_rows

    def test_every_row_has_a_team_and_a_named_actor(self, con: duckdb.DuckDBPyConnection) -> None:
        (missing,) = _one(con, "SELECT count(*) FROM company_daily WHERE team IS NULL OR actor_name IS NULL")
        assert missing == 0

    def test_no_email_is_stored(self, con: duckdb.DuckDBPyConnection) -> None:
        for table in ("admin_actors", "company_daily"):
            (hits,) = _one(con, f"SELECT count(*) FROM {table} t WHERE t::VARCHAR LIKE '%@%'")
            assert hits == 0, table

    def test_priced_tokens_match_the_mock_cost(self, con: duckdb.DuckDBPyConnection) -> None:
        cost, priced = _one(con, "SELECT sum(cost_usd), sum(priced_usd) FROM company_daily")
        assert cost == pytest.approx(priced)


class TestBudgets:
    def test_half_month_is_projected_to_the_end(self, con: duckdb.DuckDBPyConnection) -> None:
        cost, projected, covered = _one(
            con, "SELECT cost_usd, projected_usd, days_covered FROM company_budgets WHERE team = 'Platform'"
        )
        assert covered == 15 and projected == pytest.approx(float(str(cost)) * 30 / 15)

    def test_only_the_planted_spike_overruns(self, con: duckdb.DuckDBPyConnection) -> None:
        over = con.execute("SELECT team FROM company_budgets WHERE over_budget").fetchall()
        assert over == [("Growth",)]


class TestIdempotent:
    def test_a_second_load_gives_the_same_tables(self, con: duckdb.DuckDBPyConnection, mock_url: str) -> None:
        before = _one(con, "SELECT count(*), sum(cost_usd) FROM company_daily")
        write_company(con, read_company(connect("mock"), date(2026, 11, 1), date(2026, 11, 16)), LOADED_AT)
        rows, cost = _one(con, "SELECT count(*), sum(cost_usd) FROM company_daily")
        assert rows == before[0] and cost == pytest.approx(before[1])

    def test_loaded_at_is_naive_utc(self, con: duckdb.DuckDBPyConnection) -> None:
        (loaded,) = _one(con, "SELECT loaded_at FROM admin_meta")
        assert loaded == LOADED_AT


class TestPricedUsd:
    def _row(self, model: str, speed: str | None) -> UsageRow:
        return UsageRow.model_validate(
            {
                "starting_at": "2026-11-01T00:00:00Z",
                "group": {"model": model, "speed": speed},
                "usage": {"uncached_input_tokens": 1_000_000, "output_tokens": 1_000_000},
            }
        )

    def test_list_price(self) -> None:
        assert priced_usd(self._row("claude-opus-5-5", "standard"), PRICES) == pytest.approx(4.0 + 20.0)

    def test_fast_mode_uses_the_multiplier(self) -> None:
        assert priced_usd(self._row("claude-opus-5-5", "fast"), PRICES) == pytest.approx(2 * 24.0)

    def test_unknown_model_has_no_price(self) -> None:
        assert priced_usd(self._row("claude-future-9", None), PRICES) is None


class TestProjectionWithLag:
    def test_days_not_landed_do_not_dilute_the_rate(self) -> None:
        con = duckdb.connect()
        con.execute(
            "CREATE TABLE admin_meta AS SELECT DATE '2026-12-01' AS since, DATE '2026-12-03' AS until, "
            "TIMESTAMP '2026-12-01 04:00' AS refreshed_at"
        )
        con.execute(
            "CREATE TABLE admin_workspaces AS SELECT 'w1' AS workspace_id, 'Platform' AS team, "
            "1000.0 AS monthly_budget_usd"
        )
        con.execute(
            "CREATE TABLE company_daily AS SELECT DATE '2026-12-01' AS day, 'w1' AS workspace_id, "
            "'Platform' AS team, 10.0 AS cost_usd"
        )
        con.execute(COMPANY_BUDGETS_SQL)
        covered, projected = _one(con, "SELECT days_covered, projected_usd FROM company_budgets")
        assert covered == 1 and projected == pytest.approx(310.0)

    def test_unknown_workspace_keeps_its_id(self, con: duckdb.DuckDBPyConnection) -> None:
        (defaults,) = _one(
            con, "SELECT count(*) FROM company_daily WHERE team = 'Default workspace' AND workspace_id IS NOT NULL"
        )
        assert defaults == 0
