"""Write pull requests into the ledger and link transcript messages to them.

The link is a view, not a table: `ledger backfill` and `ledger load-prs` can run in either order, and
the cost per PR always reflects the latest of both.
"""

from __future__ import annotations

import duckdb

from app.lib.prs.fetch import PullRequest, RepoFolder
from app.lib.shared.tables import replace_table

REPO_FOLDERS_SCHEMA = "cwd VARCHAR, repo VARCHAR"
PRS_SCHEMA = """
    repo VARCHAR, number INTEGER, title VARCHAR, state VARCHAR, from_fork BOOLEAN, head_ref VARCHAR, head_sha VARCHAR,
    created_at TIMESTAMP, merged_at TIMESTAMP, closed_at TIMESTAMP, ci VARCHAR
"""

# A message belongs to a PR when it was written in a clone of the PR's repo, on the PR's branch,
# before the PR closed. PRs from forks are left out: their branch (often `main`) is not mine.
# A reused branch name can have several PRs; the message goes to the first one still open at that
# time, so work after a merge counts toward the next PR on that branch.
PR_MESSAGES_SQL = """
CREATE OR REPLACE VIEW pr_messages AS
WITH candidates AS (
    SELECT
        m.message_id, p.repo, p.number,
        row_number() OVER (PARTITION BY m.message_id ORDER BY p.created_at, p.number) AS pick
    FROM transcript_messages m
    JOIN sessions s USING (session_id)
    JOIN repo_folders f ON f.cwd = s.cwd
    JOIN prs p ON p.repo = f.repo AND NOT p.from_fork AND p.head_ref = m.git_branch
    WHERE m.ts <= coalesce(p.merged_at, p.closed_at, TIMESTAMP '9999-12-31')
)
SELECT message_id, repo, number FROM candidates WHERE pick = 1
"""

# Sums are cast back to BIGINT: Grafana's DuckDB plugin cannot read the HUGEINT a sum returns.
PR_COSTS_SQL = """
CREATE OR REPLACE VIEW pr_costs AS
SELECT
    p.repo, p.number, p.title, p.state, p.ci, p.created_at, p.merged_at,
    p.merged_at IS NOT NULL AS merged,
    p.merged_at IS NOT NULL AND p.ci = 'passed' AS merged_and_passed,
    count(DISTINCT m.session_id) AS sessions,
    count(m.message_id) AS api_calls,
    count(m.message_id) - count(m.cost_usd) AS unpriced_calls,
    coalesce(sum(m.input_tokens), 0)::BIGINT AS input_tokens,
    coalesce(sum(m.output_tokens), 0)::BIGINT AS output_tokens,
    coalesce(sum(m.cache_read_tokens), 0)::BIGINT AS cache_read_tokens,
    coalesce(sum(m.cache_write_5m_tokens + m.cache_write_1h_tokens), 0)::BIGINT AS cache_write_tokens,
    coalesce(sum(m.cost_usd), 0) AS cost_usd
FROM prs p
LEFT JOIN pr_messages l ON l.repo = p.repo AND l.number = p.number
LEFT JOIN transcript_messages m ON m.message_id = l.message_id
GROUP BY ALL
"""

PR_MODEL_COSTS_SQL = """
CREATE OR REPLACE VIEW pr_model_costs AS
SELECT
    l.repo, l.number, m.model,
    count(*) AS api_calls,
    sum(m.input_tokens + m.output_tokens + m.cache_read_tokens
        + m.cache_write_5m_tokens + m.cache_write_1h_tokens)::BIGINT AS tokens,
    coalesce(sum(m.cost_usd), 0) AS cost_usd
FROM pr_messages l
JOIN transcript_messages m USING (message_id)
GROUP BY ALL
"""


def _pr_rows(prs: list[PullRequest]) -> list[tuple[object, ...]]:
    return [
        (
            p.repo,
            p.number,
            p.title,
            p.state,
            p.from_fork,
            p.head_ref,
            p.head_sha,
            p.created_at,
            p.merged_at,
            p.closed_at,
            p.ci,
        )
        for p in prs
    ]


def write_prs(con: duckdb.DuckDBPyConnection, folders: list[RepoFolder], prs: list[PullRequest]) -> None:
    """Replace the folder and PR tables, and (re)create the views that link messages to PRs.

    Needs the transcript tables from `ledger backfill`, since the views are built on them.
    """
    con.execute("BEGIN TRANSACTION")
    try:
        replace_table(con, "repo_folders", REPO_FOLDERS_SCHEMA, [(f.cwd, f.repo) for f in folders])
        replace_table(con, "prs", PRS_SCHEMA, _pr_rows(prs))
        for sql in (PR_MESSAGES_SQL, PR_COSTS_SQL, PR_MODEL_COSTS_SQL):
            con.execute(sql)
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
