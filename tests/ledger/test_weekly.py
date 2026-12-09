"""Tests for the weekly report: the totals, the week boundaries, the wastes and the budget lines."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import duckdb
import pytest

from app.lib.ledger.budget import BudgetConfig
from app.lib.ledger.store import write_ledger
from app.lib.ledger.weekly import week_totals, weekly_report
from app.lib.transcripts.parse import ApiCall, Session, ToolCall, Transcripts

MONDAY = date(2026, 12, 7)
NO_LIMITS = BudgetConfig(daily_usd=None, weekly_usd=None, state_file="s.json", toast_app_id="x")


def call(session: str, index: int, when: datetime) -> ApiCall:
    """A Sonnet 5.5 call costing $0.003: 1000 input and 100 output tokens."""
    return ApiCall(
        f"{session}-m{index}",
        session,
        None,
        when + timedelta(minutes=index),
        "claude-sonnet-5-5",
        False,
        None,
        None,
        1000,
        100,
        1000,
        0,
        0,
    )


def read(session: str, index: int, when: datetime) -> ToolCall:
    return ToolCall(
        f"{session}-t{index}",
        session,
        f"{session}-m{index}",
        when + timedelta(minutes=index, seconds=1),
        "Read",
        "/repo/a.py",
        None,
        10,
        4000,
        False,
    )


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    """Week 50: 6 calls in alpha with a file read 4 times. Week 49: 2 calls in beta."""
    this, last = datetime(2026, 12, 8, 9), datetime(2026, 12, 1, 9)
    transcripts = Transcripts(
        api_calls=[call("s1", i, this) for i in range(6)] + [call("s0", i, last) for i in range(2)],
        tool_calls=[read("s1", i, this) for i in range(4)],
        sessions=[Session("s1", "alpha", None, None), Session("s0", "beta", None, None)],
    )
    connection = duckdb.connect()
    write_ledger(connection, transcripts)
    return connection


class TestWeekTotals:
    def test_counts_only_the_week(self, con: duckdb.DuckDBPyConnection) -> None:
        totals = week_totals(con, MONDAY)
        assert (totals.api_calls, totals.sessions, totals.unpriced_calls) == (6, 1, 0)
        assert totals.cost_usd == pytest.approx(6 * (1000 * 2.0 + 100 * 10.0 + 1000 * 0.1) / 1e6)
        assert totals.cache_share == pytest.approx(0.5)

    def test_an_empty_week(self, con: duckdb.DuckDBPyConnection) -> None:
        totals = week_totals(con, date(2027, 1, 4))
        assert totals.api_calls == 0 and totals.cache_share is None


class TestWeeklyReport:
    def test_sections_and_numbers(self, con: duckdb.DuckDBPyConnection) -> None:
        text = weekly_report(con, MONDAY, NO_LIMITS)
        assert text.startswith("# Claude Code week 2026-W50 (07 Dec to 13 Dec 2026)")
        assert "| Cost | $0.02 | $0.01 | +200% |" in text
        assert "| alpha | 1 |" in text and "beta" not in text
        assert "1. **Repeated read**: a.py, 4 times" in text
        assert "claude --resume s1" in text
        assert "Repeated read wasted the most." in text
        assert "No limits set." in text
        assert "/repo" not in text

    def test_last_weeks_wastes_stay_out(self, con: duckdb.DuckDBPyConnection) -> None:
        text = weekly_report(con, MONDAY - timedelta(days=7), NO_LIMITS)
        assert "No rule fired this week." in text and "Nothing to fix" in text

    def test_budget_lines(self, con: duckdb.DuckDBPyConnection) -> None:
        limits = BudgetConfig(daily_usd=0.001, weekly_usd=100.0, state_file="s.json", toast_app_id="x")
        assert "- The day 2026-12-08 cost $0.02, over the $0.00 limit." in weekly_report(con, MONDAY, limits)

    def test_a_week_with_no_use(self, con: duckdb.DuckDBPyConnection) -> None:
        assert "No Claude Code use this week." in weekly_report(con, date(2027, 1, 4), NO_LIMITS)
