"""Tests for loading cloud session totals."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb

from app.lib.cloud.sessions import read_records, write_cloud_sessions
from app.lib.ledger.report import ProjectCost, cloud_cost_per_project, merge_costs

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cloud"


def _loaded() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    write_cloud_sessions(con, read_records(FIXTURES))
    return con


class TestRecords:
    def test_later_line_wins_and_bad_lines_are_counted(self) -> None:
        sessions = read_records(FIXTURES)
        assert sessions.bad_lines == 1
        usage = sessions.records["session_plain"].usage
        assert usage is not None and usage.cost_usd == 0.2

    def test_remote_control_and_unreadable_sessions_are_left_out(self) -> None:
        ids = {row[0] for row in _loaded().execute("SELECT session_id FROM cloud_sessions").fetchall()}
        assert ids == {"session_coord", "session_thread", "session_plain"}

    def test_project_comes_from_the_project_chat_then_the_repo(self) -> None:
        rows = dict(_loaded().execute("SELECT session_id, project FROM cloud_sessions").fetchall())
        assert rows == {"session_coord": "hard-games", "session_thread": "hard-games", "session_plain": "rungwise"}

    def test_tokens_add_every_kind(self) -> None:
        (tokens,) = (
            _loaded().execute("SELECT tokens FROM cloud_sessions WHERE session_id = 'session_thread'").fetchone()
        )
        assert tokens == 20 + 200 + 5000 + 80


class TestReport:
    def test_window_uses_last_activity(self) -> None:
        costs = cloud_cost_per_project(_loaded(), datetime(2026, 12, 2, 12))
        assert [(c.project, c.sessions, c.cost_usd) for c in costs] == [("hard-games", 1, 2.0)]

    def test_merge_adds_sources_per_project(self) -> None:
        local = [ProjectCost("rungwise", 2, 10, 0, 100, 1.0)]
        cloud = [ProjectCost("rungwise", 1, 0, 0, 50, 3.0), ProjectCost("other", 1, 0, 0, 5, 0.5)]
        merged = merge_costs(local, cloud)
        assert merged[0] == ProjectCost("rungwise", 3, 10, 0, 150, 4.0)
        assert [c.project for c in merged] == ["rungwise", "other"]
