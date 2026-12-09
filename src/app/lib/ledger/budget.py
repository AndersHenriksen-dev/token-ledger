"""Optional daily and weekly spend limits: check them, and show a Windows notification once per limit passed.

Spend is the transcript ledger's estimated cost at API list price, the same number every report
shows. OTel cost covers the same sessions, so adding it would count them twice.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb

from app.lib.ledger.periods import local_today, monday_of, to_utc, week_label
from app.lib.shared.settings import Strict, config_path, read_config


class BudgetConfig(Strict):
    """The limits, where fired alerts are remembered, and the app id Windows shows them under."""

    daily_usd: float | None
    weekly_usd: float | None
    state_file: str
    toast_app_id: str


CONFIG_FILE = config_path(__name__)


def load_budget(tracked: Path = CONFIG_FILE) -> BudgetConfig:
    """Read `budget.local.yaml` when it exists, else the tracked `budget.yaml` with the limits off."""
    local = tracked.with_suffix(".local.yaml")
    return read_config(local if local.is_file() else tracked, BudgetConfig)


# Windows PowerShell 5.1 (not pwsh 7) can load the WinRT toast classes without extra modules. Title
# and text arrive through environment variables, so nothing is pasted into the script.
_TOAST_SCRIPT = """
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$type = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($type)
$texts = $xml.GetElementsByTagName('text')
$null = $texts.Item(0).AppendChild($xml.CreateTextNode($env:LEDGER_TOAST_TITLE))
$null = $texts.Item(1).AppendChild($xml.CreateTextNode($env:LEDGER_TOAST_BODY))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:LEDGER_TOAST_APP).Show($toast)
"""

_POWERSHELL = ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")
_TOAST_TIMEOUT_SECONDS = 30

SPEND_SQL = "SELECT coalesce(sum(cost_usd), 0) FROM transcript_messages WHERE ts >= $start AND ts < $end"


@dataclass(frozen=True, slots=True)
class Breach:
    """One day or week whose spend passed its limit."""

    period: str
    label: str
    spent_usd: float
    limit_usd: float

    @property
    def key(self) -> str:
        """What the state file remembers, so the same breach never notifies twice."""
        return f"{self.period}:{self.label}"

    def describe(self) -> str:
        """One plain sentence, used for the notification and the weekly report."""
        return f"The {self.period} {self.label} cost ${self.spent_usd:.2f}, over the ${self.limit_usd:.2f} limit."


def spend(con: duckdb.DuckDBPyConnection, start: date, end: date) -> float:
    """Estimated cost of every API call from local midnight on `start` up to local midnight on `end`."""
    row = con.execute(SPEND_SQL, {"start": to_utc(start), "end": to_utc(end)}).fetchone()
    return float(row[0]) if row else 0.0


def _day_breach(con: duckdb.DuckDBPyConnection, day: date, limit: float | None) -> Breach | None:
    if limit is None:
        return None
    spent = spend(con, day, day + timedelta(days=1))
    return Breach("day", day.isoformat(), spent, limit) if spent > limit else None


def _week_breach(con: duckdb.DuckDBPyConnection, monday: date, limit: float | None) -> Breach | None:
    if limit is None:
        return None
    spent = spend(con, monday, monday + timedelta(days=7))
    return Breach("week", week_label(monday), spent, limit) if spent > limit else None


def breaches_now(con: duckdb.DuckDBPyConnection, now: datetime, config: BudgetConfig) -> list[Breach]:
    """Today and this week so far, against their limits. `now` is naive UTC."""
    today = local_today(now)
    found = [_day_breach(con, today, config.daily_usd), _week_breach(con, monday_of(today), config.weekly_usd)]
    return [breach for breach in found if breach]


def breaches_in_week(con: duckdb.DuckDBPyConnection, monday: date, config: BudgetConfig) -> list[Breach]:
    """Every day of the week, and the week itself, against their limits."""
    days = [_day_breach(con, monday + timedelta(days=offset), config.daily_usd) for offset in range(7)]
    found = [*days, _week_breach(con, monday, config.weekly_usd)]
    return [breach for breach in found if breach]


def show_toast(title: str, body: str, app_id: str) -> bool:
    """Show a Windows notification. Returns False where there is no Windows PowerShell to show it."""
    if sys.platform != "win32":
        return False
    env = os.environ | {"LEDGER_TOAST_TITLE": title, "LEDGER_TOAST_BODY": body, "LEDGER_TOAST_APP": app_id}
    # The full path, so a powershell.exe in the current folder is never the one that runs.
    shell = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), *_POWERSHELL)
    command = [str(shell), "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT]
    try:
        done = subprocess.run(command, env=env, check=False, capture_output=True, timeout=_TOAST_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


Notifier = Callable[[str, str, str], bool]


def _read_state(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def notify_new(breaches: list[Breach], state: Path, app_id: str, notifier: Notifier = show_toast) -> list[Breach]:
    """Notify every breach not notified before, remember it, and return the ones just notified.

    A breach is remembered only once its notification was shown, so a failed toast tries again on
    the next run.
    """
    seen = _read_state(state)
    shown = [b for b in breaches if b.key not in seen and notifier("Claude Code budget", b.describe(), app_id)]
    if shown:
        state.parent.mkdir(parents=True, exist_ok=True)
        partial = state.with_suffix(".tmp")
        partial.write_text(json.dumps(sorted(seen | {b.key for b in shown})), encoding="utf-8")
        os.replace(partial, state)
    return shown


def format_status(config: BudgetConfig, breaches: list[Breach], shown: list[Breach]) -> str:
    """What `ledger alerts` prints."""
    if config.daily_usd is None and config.weekly_usd is None:
        return "No budget limits set. Add daily_usd or weekly_usd to src/app/config/ledger/budget.local.yaml."
    if not breaches:
        return "Within budget."
    lines = [breach.describe() for breach in breaches]
    if shown:
        lines.append(f"Notified {len(shown)} new.")
    return "\n".join(lines)
