"""Local days and ISO weeks as UTC bounds, so reports and limits follow my clock and the ledger stays in UTC."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.lib.shared.settings import Strict, config_for


class PeriodsConfig(Strict):
    """The time zone days and weeks are counted in."""

    timezone: str


CONFIG = config_for(__name__, PeriodsConfig)
ZONE = ZoneInfo(CONFIG.timezone)


def to_utc(day: date) -> datetime:
    """Local midnight at the start of `day`, as naive UTC like the ledger's timestamps."""
    return datetime.combine(day, time(), ZONE).astimezone(UTC).replace(tzinfo=None)


def to_local(moment: datetime) -> datetime:
    """A naive UTC timestamp from the ledger, as naive local time for display."""
    return moment.replace(tzinfo=UTC).astimezone(ZONE).replace(tzinfo=None)


def local_today(now: datetime) -> date:
    """The local date at `now` (naive UTC)."""
    return to_local(now).date()


def monday_of(day: date) -> date:
    """The Monday that starts the ISO week holding `day`."""
    return day - timedelta(days=day.weekday())


def parse_week(label: str) -> date:
    """Read a week such as `2026-W49` and return its Monday."""
    try:
        year, week = label.strip().upper().split("-W")
        return date.fromisocalendar(int(year), int(week), 1)
    except ValueError as error:
        raise ValueError(f"expected a week such as 2026-W49, got {label!r}") from error


def week_label(monday: date) -> str:
    """The ISO label of the week starting on `monday`, such as `2026-W49`."""
    year, week, _ = monday.isocalendar()
    return f"{year}-W{week:02d}"
