"""Tests for the budget limits: which days and weeks pass them, and that each notifies only once."""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger import budget
from app.lib.ledger.budget import (
    Breach,
    BudgetConfig,
    breaches_in_week,
    breaches_now,
    format_status,
    load_budget,
    notify_new,
    spend,
)

APP = "app-id"


def config(daily: float | None = 1.0, weekly: float | None = 3.0) -> BudgetConfig:
    return BudgetConfig(daily_usd=daily, weekly_usd=weekly, state_file="state.json", toast_app_id=APP)


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    """$2 on Monday 7 December local time (one call just after local midnight), $0.50 on Tuesday."""
    connection = duckdb.connect()
    connection.execute("CREATE TABLE transcript_messages (ts TIMESTAMP, cost_usd DOUBLE)")
    connection.execute(
        "INSERT INTO transcript_messages VALUES "
        "('2026-12-06 23:10', 1.5), ('2026-12-07 12:00', 0.5), ('2026-12-08 12:00', 0.5), "
        "('2026-12-08 13:00', NULL), ('2026-12-06 12:00', 9.0)"
    )
    return connection


class TestSpend:
    def test_counts_local_days(self, con: duckdb.DuckDBPyConnection) -> None:
        assert spend(con, date(2026, 12, 7), date(2026, 12, 8)) == pytest.approx(2.0)
        assert spend(con, date(2026, 12, 6), date(2026, 12, 7)) == pytest.approx(9.0)

    def test_an_empty_range_costs_nothing(self, con: duckdb.DuckDBPyConnection) -> None:
        assert spend(con, date(2027, 1, 1), date(2027, 1, 2)) == 0.0


class TestBreaches:
    def test_today_and_this_week(self, con: duckdb.DuckDBPyConnection) -> None:
        found = breaches_now(con, datetime(2026, 12, 7, 20, 0), config(weekly=1.5))
        assert [b.key for b in found] == ["day:2026-12-07", "week:2026-W50"]

    def test_a_whole_week(self, con: duckdb.DuckDBPyConnection) -> None:
        found = breaches_in_week(con, date(2026, 12, 7), config())
        assert [b.key for b in found] == ["day:2026-12-07"]
        assert found[0].describe() == "The day 2026-12-07 cost $2.00, over the $1.00 limit."

    def test_no_limits_no_breaches(self, con: duckdb.DuckDBPyConnection) -> None:
        assert breaches_in_week(con, date(2026, 12, 7), config(None, None)) == []


class TestNotify:
    breach = Breach("day", "2026-12-07", 2.0, 1.0)

    def test_notifies_once(self, tmp_path: Path) -> None:
        shown: list[str] = []

        def notifier(title: str, body: str, app_id: str) -> bool:
            shown.append(body)
            return True

        state = tmp_path / "sub" / "state.json"
        assert notify_new([self.breach], state, APP, notifier) == [self.breach]
        assert notify_new([self.breach], state, APP, notifier) == []
        assert len(shown) == 1

    def test_a_failed_toast_tries_again(self, tmp_path: Path) -> None:
        state = tmp_path / "state.json"
        assert notify_new([self.breach], state, APP, lambda *_: False) == []
        assert not state.exists()
        assert notify_new([self.breach], state, APP, lambda *_: True) == [self.breach]

    def test_a_broken_state_file_is_ignored(self, tmp_path: Path) -> None:
        state = tmp_path / "state.json"
        state.write_text("not json", encoding="utf-8")
        assert notify_new([self.breach], state, APP, lambda *_: True) == [self.breach]

    def test_toast_is_skipped_off_windows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        assert budget.show_toast("t", "b", APP) is False

    def test_toast_passes_text_through_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: dict[str, object] = {}

        class Done:
            returncode = 0

        def run(command: list[str], **kwargs: object) -> Done:
            seen["command"], seen["env"] = command, kwargs["env"]
            return Done()

        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(budget.subprocess, "run", run)
        assert budget.show_toast("Title", "Body; rm -rf", APP) is True
        assert "Body" not in " ".join(seen["command"])  # type: ignore[arg-type]
        assert str(seen["command"][0]).endswith("powershell.exe")  # type: ignore[index]
        assert seen["env"]["LEDGER_TOAST_BODY"] == "Body; rm -rf"  # type: ignore[index]


class TestConfig:
    def test_the_tracked_file_has_the_limits_off(self) -> None:
        shipped = budget.read_config(budget.CONFIG_FILE, BudgetConfig)
        assert shipped.daily_usd is None and shipped.weekly_usd is None

    def test_a_local_file_wins(self, tmp_path: Path) -> None:
        tracked = tmp_path / "budget.yaml"
        tracked.write_text(budget.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        assert load_budget(tracked).daily_usd is None
        (tmp_path / "budget.local.yaml").write_text(
            "daily_usd: 5\nweekly_usd: null\nstate_file: s.json\ntoast_app_id: x\n", encoding="utf-8"
        )
        assert load_budget(tracked).daily_usd == 5

    def test_status_lines(self) -> None:
        assert "No budget limits" in format_status(config(None, None), [], [])
        assert format_status(config(), [], []) == "Within budget."
        breach = Breach("week", "2026-W50", 4.0, 3.0)
        assert format_status(config(), [breach], [breach]).endswith("Notified 1 new.")


class TestToastFailures:
    def test_a_missing_powershell_is_not_a_crash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def run(*_: object, **__: object) -> None:
            raise FileNotFoundError

        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(budget.subprocess, "run", run)
        assert budget.show_toast("t", "b", APP) is False
