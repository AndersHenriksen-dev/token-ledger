"""Reports over the ledger: what each project cost in a time window."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

import duckdb

_WINDOW = re.compile(r"^(\d+)d$")
MAX_DAYS = 36_500

COST_PER_PROJECT_SQL = """
SELECT
    s.project,
    count(DISTINCT m.session_id) AS sessions,
    count(*) AS api_calls,
    count(*) - count(m.cost_usd) AS unpriced_calls,
    sum(m.input_tokens + m.output_tokens + m.cache_read_tokens
        + m.cache_write_5m_tokens + m.cache_write_1h_tokens) AS tokens,
    coalesce(sum(m.cost_usd), 0) AS cost_usd
FROM transcript_messages m
JOIN sessions s USING (session_id)
WHERE m.ts >= $since
GROUP BY s.project
ORDER BY cost_usd DESC, s.project
"""


@dataclass(frozen=True, slots=True)
class ProjectCost:
    """One project's spend in the window."""

    project: str
    sessions: int
    api_calls: int
    unpriced_calls: int
    tokens: int
    cost_usd: float


def parse_window(text: str) -> timedelta:
    """Read a window such as `30d`. Days are the only unit until a report needs another."""
    match = _WINDOW.match(text.strip())
    if match is None or not 0 < int(match.group(1)) <= MAX_DAYS:
        raise ValueError(f"expected a number of days such as 30d, got {text!r}")
    return timedelta(days=int(match.group(1)))


def cost_per_project(con: duckdb.DuckDBPyConnection, since: datetime) -> list[ProjectCost]:
    """Cost, tokens and sessions per project for API calls at or after `since` (naive UTC)."""
    rows = con.execute(COST_PER_PROJECT_SQL, {"since": since}).fetchall()
    return [ProjectCost(*row) for row in rows]


def format_report(costs: list[ProjectCost], since: datetime) -> str:
    """A plain-text table, most expensive project first, with a total line."""
    header = f"{'project':<32} {'sessions':>8} {'calls':>8} {'tokens':>14} {'cost_usd':>10}"
    lines = [f"Cost per project since {since:%Y-%m-%d %H:%M} UTC (API list price)", header, "-" * len(header)]
    lines += [
        f"{c.project[:32]:<32} {c.sessions:>8} {c.api_calls:>8} {c.tokens:>14,} {c.cost_usd:>10.2f}" for c in costs
    ]
    total = sum(c.cost_usd for c in costs)
    lines += ["-" * len(header), f"{'total':<32} {'':>8} {'':>8} {'':>14} {total:>10.2f}"]
    unpriced = sum(c.unpriced_calls for c in costs)
    if unpriced:
        lines.append(f"{unpriced} calls used a model with no price and are not in the cost.")
    return "\n".join(lines)
