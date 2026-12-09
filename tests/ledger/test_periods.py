"""Tests for local days and ISO weeks, across the daylight saving change."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.lib.ledger.periods import local_today, monday_of, parse_week, to_local, to_utc, week_label


class TestPeriods:
    def test_local_midnight_in_winter_and_summer(self) -> None:
        assert to_utc(date(2026, 12, 7)) == datetime(2026, 12, 6, 23, 0)
        assert to_utc(date(2026, 7, 6)) == datetime(2026, 7, 5, 22, 0)

    def test_late_utc_evening_is_already_tomorrow_locally(self) -> None:
        assert local_today(datetime(2026, 12, 6, 23, 30)) == date(2026, 12, 7)
        assert to_local(datetime(2026, 12, 6, 23, 30)) == datetime(2026, 12, 7, 0, 30)

    def test_weeks_start_on_monday(self) -> None:
        assert monday_of(date(2026, 12, 13)) == date(2026, 12, 7)
        assert week_label(date(2026, 12, 7)) == "2026-W50"
        assert parse_week("2026-w50") == date(2026, 12, 7)

    def test_week_one_can_start_in_the_year_before(self) -> None:
        assert parse_week("2026-W01") == date(2025, 12, 29)
        assert week_label(date(2025, 12, 29)) == "2026-W01"

    @pytest.mark.parametrize("label", ["week", "2026-W54", "2026W1"])
    def test_bad_week_is_a_clean_error(self, label: str) -> None:
        with pytest.raises(ValueError, match="2026-W49"):
            parse_week(label)
