"""Every reconciliation reason, on hand-made tables where the right answer is known."""

from __future__ import annotations

import duckdb
import pytest

from app.lib.admin.reconcile import (
    ADMIN_ONLY,
    MATCH,
    NOT_BILLED,
    NOT_LANDED,
    PRICE_GAP,
    TOKEN_GAP,
    format_reconciliation,
    reconcile,
)

# (day, model, otel cost, otel tokens, admin cost, admin tokens) -> the reason expected.
CASES = [
    ("2026-11-02", "m-match", 1.00, 1000, 1.005, 1000, MATCH),
    ("2026-11-03", "m-price", 1.00, 1000, 1.50, 1000, PRICE_GAP),
    ("2026-11-04", "m-tokens", 1.00, 1000, 2.00, 2000, TOKEN_GAP),
    ("2026-11-05", "m-local", 1.00, 1000, None, None, NOT_BILLED),
    ("2026-11-06", "m-admin", None, None, 3.00, 3000, ADMIN_ONLY),
    ("2026-11-09", "m-late", 1.00, 1000, None, None, NOT_LANDED),
]


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE admin_meta AS SELECT DATE '2026-11-01' AS since, DATE '2026-11-10' AS until, "
        "TIMESTAMP '2026-11-09 04:00' AS refreshed_at"
    )
    con.execute(
        "CREATE TABLE otel_events (ts TIMESTAMP, event_name VARCHAR, model VARCHAR, cost_usd DOUBLE, "
        "input_tokens BIGINT, output_tokens BIGINT, cache_read_tokens BIGINT, cache_creation_tokens BIGINT)"
    )
    con.execute(
        "CREATE TABLE company_daily (day DATE, model VARCHAR, product VARCHAR, cost_usd DOUBLE, priced_usd DOUBLE, "
        "uncached_input_tokens BIGINT, cache_read_tokens BIGINT, cache_write_tokens BIGINT, output_tokens BIGINT)"
    )
    for day, model, otel_usd, otel_tokens, admin_usd, admin_tokens, _ in CASES:
        if otel_usd is not None:
            con.execute(
                "INSERT INTO otel_events VALUES (?::TIMESTAMP + INTERVAL 9 HOUR, 'api_request', ?, ?, ?, 0, 0, 0)",
                [day, model, otel_usd, otel_tokens],
            )
        if admin_usd is not None:
            con.execute(
                "INSERT INTO company_daily VALUES (?, ?, 'claude_code', ?, ?, ?, 0, 0, 0)",
                [day, model, admin_usd, admin_usd, admin_tokens],
            )
    # Outside the Admin range, and not Claude Code: neither may show up.
    con.execute("INSERT INTO otel_events VALUES ('2026-10-01 09:00', 'api_request', 'm-old', 1, 1, 0, 0, 0)")
    con.execute("INSERT INTO company_daily VALUES ('2026-11-02', 'm-api', 'messages_api', 9, 9, 9, 0, 0, 0)")
    return con


class TestReasons:
    def test_each_case_gets_its_reason(self, con: duckdb.DuckDBPyConnection) -> None:
        reconcile(con)
        got = dict(con.execute("SELECT model, reason FROM reconciliation").fetchall())
        assert got == {model: reason for _, model, *_, reason in CASES}

    def test_gap_is_admin_minus_local(self, con: duckdb.DuckDBPyConnection) -> None:
        reconcile(con)
        gaps = dict(con.execute("SELECT model, gap_usd FROM reconciliation").fetchall())
        assert gaps["m-price"] == pytest.approx(0.5) and gaps["m-local"] == pytest.approx(-1.0)

    def test_transcripts_stand_in_when_there_is_no_otel(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute("DROP TABLE otel_events")
        con.execute(
            "CREATE TABLE transcript_messages AS SELECT TIMESTAMP '2026-11-02 10:00' AS ts, 'm-match' AS model, "
            "1.0 AS cost_usd, 1000 AS input_tokens, 0 AS output_tokens, 0 AS cache_read_tokens, "
            "0 AS cache_write_5m_tokens, 0 AS cache_write_1h_tokens"
        )
        reconcile(con)
        row = con.execute("SELECT local_source, reason FROM reconciliation WHERE model = 'm-match'").fetchone()
        assert row == ("transcripts", MATCH)

    def test_totals_by_reason(self, con: duckdb.DuckDBPyConnection) -> None:
        totals = {t.reason: t for t in reconcile(con)}
        assert totals[ADMIN_ONLY].admin_usd == pytest.approx(3.0) and totals[ADMIN_ONLY].rows == 1
        assert "Admin only" in format_reconciliation(list(totals.values()))

    def test_without_admin_data_it_says_what_to_run(self) -> None:
        with pytest.raises(SystemExit, match="load-admin"):
            reconcile(duckdb.connect())


class TestPriceCheck:
    def test_matching_and_stale_prices(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute("INSERT INTO company_daily VALUES ('2026-11-03', 'm-stale', 'claude_code', 2, 1, 1, 0, 0, 0)")
        con.execute("INSERT INTO company_daily VALUES ('2026-11-03', 'm-new', 'claude_code', 2, NULL, 1, 0, 0, 0)")
        reconcile(con)
        got = dict(con.execute("SELECT model, reason FROM admin_price_check").fetchall())
        assert got["m-match"] == "match" and got["m-stale"] == "price table or discount"
        assert got["m-new"] == "no price in prices.yaml"
