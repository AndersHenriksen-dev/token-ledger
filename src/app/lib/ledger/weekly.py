"""The weekly report: what one ISO week cost, the biggest wastes, one fix to try, and any budget passed.

Written as Markdown to `outputs/`, which is git-ignored, because it holds my real dollar amounts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import duckdb

from app.lib.ledger.budget import BudgetConfig, breaches_in_week
from app.lib.ledger.periods import CONFIG as PERIODS
from app.lib.ledger.periods import to_local, to_utc, week_label
from app.lib.shared.settings import Strict, config_for
from app.lib.waste.rules import CONFIG as RULES
from app.lib.waste.rules import WasteHit, find_waste


class WeeklyConfig(Strict):
    """Where the report goes and how long its lists are."""

    dir_name: str
    top_projects: int
    top_wastes: int


CONFIG = config_for(__name__, WeeklyConfig)

TOTALS_SQL = """
SELECT
    coalesce(sum(cost_usd), 0), count(*), count(DISTINCT session_id), count(*) - count(cost_usd),
    coalesce(sum(cache_read_tokens), 0),
    coalesce(sum(input_tokens + cache_read_tokens + cache_write_5m_tokens + cache_write_1h_tokens), 0)
FROM transcript_messages
WHERE ts >= $start AND ts < $end
"""
PROJECTS_SQL = """
SELECT s.project, count(DISTINCT m.session_id), coalesce(sum(m.cost_usd), 0) AS cost_usd
FROM transcript_messages m
JOIN sessions s USING (session_id)
WHERE m.ts >= $start AND m.ts < $end
GROUP BY s.project
ORDER BY cost_usd DESC, s.project
"""
PROJECT_OF_SQL = "SELECT session_id, project FROM sessions"

RULE_NAMES = {
    "repeated_read": "Repeated read",
    "test_reruns": "Test re-runs",
    "huge_output": "Huge tool output",
    "low_cache_hit": "Low cache hit",
    "error_loop": "Error loop",
    "expensive_subagent": "Expensive model for small work",
}


@dataclass(frozen=True, slots=True)
class WeekTotals:
    """One week's spend and how much of its prompt came from the cache."""

    cost_usd: float
    api_calls: int
    sessions: int
    unpriced_calls: int
    cache_read_tokens: int
    prompt_tokens: int

    @property
    def cache_share(self) -> float | None:
        """Cache reads as a share of all prompt tokens, or None for a week with no calls."""
        return self.cache_read_tokens / self.prompt_tokens if self.prompt_tokens else None


def week_totals(con: duckdb.DuckDBPyConnection, monday: date) -> WeekTotals:
    """Spend, calls and cache share for the week starting on `monday`."""
    bounds = {"start": to_utc(monday), "end": to_utc(monday + timedelta(days=7))}
    row = con.execute(TOTALS_SQL, bounds).fetchone()
    return WeekTotals(*row) if row else WeekTotals(0.0, 0, 0, 0, 0, 0)


def _change(now: float, before: float) -> str:
    return f"{(now - before) / before:+.0%}" if before else "n/a"


def _share(value: float | None) -> str:
    return f"{value:.0%}" if value is not None else "n/a"


def _summary(this: WeekTotals, last: WeekTotals) -> list[str]:
    return [
        "| | This week | Last week | Change |",
        "|---|---:|---:|---:|",
        f"| Cost | ${this.cost_usd:,.2f} | ${last.cost_usd:,.2f} | {_change(this.cost_usd, last.cost_usd)} |",
        f"| API calls | {this.api_calls:,} | {last.api_calls:,} | {_change(this.api_calls, last.api_calls)} |",
        f"| Sessions | {this.sessions:,} | {last.sessions:,} | {_change(this.sessions, last.sessions)} |",
        f"| Prompt read from cache | {_share(this.cache_share)} | {_share(last.cache_share)} | |",
    ]


def _projects(con: duckdb.DuckDBPyConnection, monday: date, total: float) -> list[str]:
    bounds = {"start": to_utc(monday), "end": to_utc(monday + timedelta(days=7))}
    rows = con.execute(PROJECTS_SQL, bounds).fetchall()[: CONFIG.top_projects]
    if not rows:
        return ["No Claude Code use this week."]
    lines = ["| Project | Sessions | Cost | Share |", "|---|---:|---:|---:|"]
    lines += [f"| {p} | {n} | ${c:,.2f} | {_share(c / total if total else None)} |" for p, n, c in rows]
    return lines


def _wastes(hits: list[WasteHit], projects: dict[str, str], week_cost: float) -> list[str]:
    if not hits:
        return ["No rule fired this week."]
    total = sum(hit.wasted_usd for hit in hits)
    share = _share(total / week_cost if week_cost else None)
    lines = [
        f"Estimated waste: ${total:,.2f}, {share} of the week's cost. Rules can overlap, so this is an upper bound."
    ]
    lines += ["", "| Rule | Hits | Wasted |", "|---|---:|---:|"]
    for rule, name in RULE_NAMES.items():
        of_rule = [hit for hit in hits if hit.rule == rule]
        if of_rule:
            lines.append(f"| {name} | {len(of_rule)} | ${sum(hit.wasted_usd for hit in of_rule):,.2f} |")
    lines.append("")
    for rank, hit in enumerate(hits[: CONFIG.top_wastes], start=1):
        lines.append(
            f"{rank}. **{RULE_NAMES[hit.rule]}**: {hit.detail}, {hit.occurrences} times, ${hit.wasted_usd:,.2f}. "
            f"Project {projects.get(hit.session_id, 'unknown')}, {to_local(hit.ts):%a %d %b %H:%M}. "
            f"Open it with `claude --resume {hit.session_id}`."
        )
    return lines


def _fix(hits: list[WasteHit]) -> list[str]:
    if not hits:
        return ["Nothing to fix: no rule fired."]
    by_rule: dict[str, float] = {}
    for hit in hits:
        by_rule[hit.rule] = by_rule.get(hit.rule, 0.0) + hit.wasted_usd
    worst = max(by_rule, key=lambda rule: by_rule[rule])
    return [f"{RULE_NAMES[worst]} wasted the most. {RULES.fixes[worst]}"]


def _budget(con: duckdb.DuckDBPyConnection, monday: date, budget: BudgetConfig) -> list[str]:
    if budget.daily_usd is None and budget.weekly_usd is None:
        return ["No limits set."]
    breaches = breaches_in_week(con, monday, budget)
    return [f"- {breach.describe()}" for breach in breaches] or ["Within every limit."]


def weekly_report(con: duckdb.DuckDBPyConnection, monday: date, budget: BudgetConfig) -> str:
    """The Markdown report for the ISO week starting on `monday`."""
    this, last = week_totals(con, monday), week_totals(con, monday - timedelta(days=7))
    start, end = to_utc(monday), to_utc(monday + timedelta(days=7))
    hits = [hit for hit in find_waste(con) if start <= hit.ts < end]
    projects = dict(con.execute(PROJECT_OF_SQL).fetchall())
    sunday = monday + timedelta(days=6)
    lines = [
        f"# Claude Code week {week_label(monday)} ({monday:%d %b} to {sunday:%d %b %Y})",
        "",
        f"Estimated cost at API list price. Days in {PERIODS.timezone} time.",
        "",
        *_summary(this, last),
    ]
    if this.unpriced_calls:
        lines += ["", f"{this.unpriced_calls} calls used a model with no price and are not in the cost."]
    lines += ["", "## Cost per project", "", *_projects(con, monday, this.cost_usd)]
    lines += ["", "## Biggest wastes", "", *_wastes(hits, projects, this.cost_usd)]
    lines += ["", "## Fix to try", "", *_fix(hits)]
    lines += ["", "## Budget", "", *_budget(con, monday, budget)]
    return "\n".join(lines) + "\n"
