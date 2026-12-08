"""Tests for the cost-per-project report."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.report import ProjectCost, cost_per_project, format_report, parse_window
from app.lib.ledger.store import write_ledger
from app.lib.transcripts.parse import read_transcripts, transcript_files

FIXTURE = Path(__file__).parents[1] / "fixtures" / "transcripts"
NOW = datetime(2026, 12, 8)


@pytest.fixture(scope="module")
def con() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    write_ledger(connection, read_transcripts(transcript_files(FIXTURE), FIXTURE))
    return connection


class TestParseWindow:
    def test_reads_days(self) -> None:
        assert parse_window("30d") == timedelta(days=30)

    @pytest.mark.parametrize("text", ["30", "0d", "2w", "-1d", "", "99999999999d"])
    def test_rejects_anything_else(self, text: str) -> None:
        with pytest.raises(ValueError):
            parse_window(text)


class TestCostPerProject:
    def test_counts_only_calls_in_the_window(self, con: duckdb.DuckDBPyConnection) -> None:
        costs = cost_per_project(con, NOW - timedelta(days=30))
        assert [c.project for c in costs] == ["alpha"]
        alpha = costs[0]
        assert (alpha.sessions, alpha.api_calls, alpha.unpriced_calls) == (2, 4, 1)
        assert alpha.cost_usd == pytest.approx(0.0048 + 0.01197 + 0.048)

    def test_includes_older_projects_in_a_longer_window(self, con: duckdb.DuckDBPyConnection) -> None:
        costs = cost_per_project(con, NOW - timedelta(days=120))
        assert {c.project: round(c.cost_usd, 6) for c in costs}["beta"] == 0.0045


class TestFormatReport:
    def test_shows_total_and_unpriced_calls(self) -> None:
        text = format_report([ProjectCost("alpha", 2, 4, 1, 100, 1.5), ProjectCost("beta", 1, 1, 0, 10, 0.25)], NOW)
        assert "1.75" in text.splitlines()[-2]
        assert "1 calls used a model with no price" in text
