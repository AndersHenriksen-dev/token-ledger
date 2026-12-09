"""The cost per PR report: what each PR cost, whether it merged, and whether its CI passed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median

import duckdb

PR_COSTS_SQL = """
SELECT repo, number, title, state, ci, merged, merged_and_passed, sessions, unpriced_calls,
    input_tokens + output_tokens + cache_read_tokens + cache_write_tokens AS tokens, cost_usd, inferred_cost_usd
FROM pr_costs
WHERE created_at >= $since
ORDER BY created_at DESC, repo, number
"""

# Cost in the window that no PR claims: work on main, on a branch with no PR, or after the PR closed.
UNLINKED_SQL = """
SELECT coalesce(sum(m.cost_usd), 0), coalesce(sum(m.cost_usd) FILTER (l.message_id IS NULL), 0)
FROM transcript_messages m
LEFT JOIN pr_messages l USING (message_id)
WHERE m.ts >= $since
"""


@dataclass(frozen=True, slots=True)
class PrCost:
    """One PR's spend and outcome."""

    repo: str
    number: int
    title: str
    state: str
    ci: str
    merged: bool
    merged_and_passed: bool
    sessions: int
    unpriced_calls: int
    tokens: int
    cost_usd: float
    inferred_cost_usd: float


@dataclass(frozen=True, slots=True)
class PrReport:
    """Every PR opened in the window, plus how much of the window's cost is linked to one."""

    since: datetime
    prs: list[PrCost]
    total_cost_usd: float
    unlinked_cost_usd: float


def pr_report(con: duckdb.DuckDBPyConnection, since: datetime) -> PrReport:
    """PRs opened at or after `since` (naive UTC), and the window's cost that no PR claims."""
    prs = [PrCost(*row) for row in con.execute(PR_COSTS_SQL, {"since": since}).fetchall()]
    total, unlinked = con.execute(UNLINKED_SQL, {"since": since}).fetchone() or (0.0, 0.0)
    return PrReport(since, prs, float(total), float(unlinked))


def _pr_name(pr: PrCost) -> str:
    """`name#12`: the owner is the same on every row, and dropping it keeps the number visible."""
    return f"{pr.repo.split('/')[-1]}#{pr.number}"


def _outcome(pr: PrCost) -> str:
    return "merged" if pr.merged else pr.state


def _summary(report: PrReport) -> list[str]:
    prs = report.prs
    if not prs:
        return ["No PRs opened in this window."]
    merged = [p for p in prs if p.merged]
    passed = sum(p.merged_and_passed for p in prs)
    worked = [p.cost_usd for p in merged if p.sessions]
    lines = [
        f"{len(prs)} PRs: {len(merged)} merged ({len(merged) / len(prs):.0%}), "
        f"{passed} merged with CI passed ({passed / len(prs):.0%}).",
        f"{sum(1 for p in prs if p.sessions)} PRs have local sessions."
        + (f" Median cost per merged PR with sessions: {median(worked):.2f}." if worked else ""),
    ]
    linked = sum(p.cost_usd for p in prs)
    if linked:
        inferred = sum(p.inferred_cost_usd for p in prs)
        lines.append(f"Linked through git or gh commands, not the transcript's branch: {inferred / linked:.0%}.")
    if report.total_cost_usd:
        share = report.unlinked_cost_usd / report.total_cost_usd
        lines.append(f"Cost not linked to any PR: {report.unlinked_cost_usd:.2f} ({share:.0%} of the window).")
    unpriced = sum(p.unpriced_calls for p in prs)
    if unpriced:
        lines.append(f"{unpriced} calls used a model with no price and are not in the cost.")
    return lines


def format_pr_report(report: PrReport) -> str:
    """A plain-text table, newest PR first, then the merge and CI rates and the unlinked cost."""
    header = f"{'pr':<30} {'outcome':<7} {'ci':<7} {'sessions':>8} {'tokens':>14} {'cost_usd':>9}  title"
    lines = [f"Cost per PR opened since {report.since:%Y-%m-%d %H:%M} UTC (API list price)", header, "-" * len(header)]
    lines += [
        f"{_pr_name(p)[:30]:<30} {_outcome(p):<7} {p.ci:<7} {p.sessions:>8} {p.tokens:>14,} "
        f"{p.cost_usd:>9.2f}  {p.title[:40]}"
        for p in report.prs
    ]
    return "\n".join([*lines, "-" * len(header), *_summary(report)])
