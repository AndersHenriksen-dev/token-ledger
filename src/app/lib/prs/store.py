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

# Folders are compared without case and separator differences, the way Windows treats them.
FOLDER_KEY_SQL = "CREATE OR REPLACE MACRO folder_key(p) AS rtrim(lower(replace(p, '\\', '/')), '/')"

# Where each message was made: its line's folder (falling back to the session's) and its repo.
MESSAGE_PLACES_SQL = """
CREATE OR REPLACE VIEW message_places AS
SELECT m.message_id, m.session_id, m.ts, m.git_branch, f.repo
FROM transcript_messages m
JOIN sessions s USING (session_id)
LEFT JOIN repo_folders f ON folder_key(f.cwd) = folder_key(coalesce(m.cwd, s.cwd))
"""

# The branch of each message. A line's own `gitBranch` wins when it names one. A line that says only
# `HEAD` (a session started outside a repo, or a detached checkout) takes the last branch the session's
# git or gh commands moved to, at or before that message and in the same repo. When the message's
# folder is not a repo, the command's repo is used.
MESSAGE_BRANCHES_SQL = """
CREATE OR REPLACE VIEW message_branches AS
WITH moves AS (
    SELECT e.session_id, e.ts, e.seq, e.branch, coalesce(e.repo, f.repo) AS repo
    FROM transcript_branch_events e
    LEFT JOIN repo_folders f ON folder_key(f.cwd) = folder_key(e.folder)
    WHERE coalesce(e.repo, f.repo) IS NOT NULL
),
inferred AS (
    SELECT
        m.message_id, m.ts, v.repo, v.branch,
        row_number() OVER (PARTITION BY m.message_id ORDER BY v.ts DESC, v.seq DESC) AS pick
    FROM message_places m
    JOIN moves v ON v.session_id = m.session_id AND v.ts <= m.ts
        AND (m.repo IS NULL OR lower(v.repo) = lower(m.repo))
    WHERE coalesce(m.git_branch, 'HEAD') = 'HEAD'
)
SELECT message_id, ts, repo, git_branch AS branch, false AS inferred
FROM message_places
WHERE coalesce(git_branch, 'HEAD') <> 'HEAD' AND repo IS NOT NULL
UNION ALL
SELECT message_id, ts, repo, branch, true FROM inferred WHERE pick = 1
"""

# A message belongs to a PR when its repo and branch are the PR's and it was made before the PR
# closed. PRs from forks are left out: their branch (often `main`) is not mine. A reused branch
# name can have several PRs; the message goes to the first one still open at that time, so work
# after a merge counts toward the next PR on that branch.
PR_MESSAGES_SQL = """
CREATE OR REPLACE VIEW pr_messages AS
WITH candidates AS (
    SELECT
        b.message_id, p.repo, p.number, b.inferred,
        row_number() OVER (PARTITION BY b.message_id ORDER BY p.created_at, p.number) AS pick
    FROM message_branches b
    JOIN prs p ON lower(p.repo) = lower(b.repo) AND p.head_ref = b.branch AND NOT p.from_fork
    WHERE b.ts <= coalesce(p.merged_at, p.closed_at, TIMESTAMP '9999-12-31')
)
SELECT message_id, repo, number, inferred FROM candidates WHERE pick = 1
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
    count(m.message_id) FILTER (l.inferred) AS inferred_calls,
    coalesce(sum(m.input_tokens), 0)::BIGINT AS input_tokens,
    coalesce(sum(m.output_tokens), 0)::BIGINT AS output_tokens,
    coalesce(sum(m.cache_read_tokens), 0)::BIGINT AS cache_read_tokens,
    coalesce(sum(m.cache_write_5m_tokens + m.cache_write_1h_tokens), 0)::BIGINT AS cache_write_tokens,
    coalesce(sum(m.cost_usd), 0) AS cost_usd,
    coalesce(sum(m.cost_usd) FILTER (l.inferred), 0) AS inferred_cost_usd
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


def _folder_key(path: str) -> str:
    """The same key as the `folder_key` macro, so one folder spelled two ways is one row."""
    return path.replace("\\", "/").lower().rstrip("/")


def _folder_rows(folders: list[RepoFolder]) -> list[tuple[str, str]]:
    unique: dict[str, RepoFolder] = {}
    for folder in folders:
        unique.setdefault(_folder_key(folder.cwd), folder)
    return [(f.cwd, f.repo) for f in unique.values()]


def write_prs(con: duckdb.DuckDBPyConnection, folders: list[RepoFolder], prs: list[PullRequest]) -> None:
    """Replace the folder and PR tables, and (re)create the views that link messages to PRs.

    Needs the transcript tables from `ledger backfill`, since the views are built on them.
    """
    con.execute("BEGIN TRANSACTION")
    try:
        replace_table(con, "repo_folders", REPO_FOLDERS_SCHEMA, _folder_rows(folders))
        replace_table(con, "prs", PRS_SCHEMA, _pr_rows(prs))
        for sql in (
            FOLDER_KEY_SQL,
            MESSAGE_PLACES_SQL,
            MESSAGE_BRANCHES_SQL,
            PR_MESSAGES_SQL,
            PR_COSTS_SQL,
            PR_MODEL_COSTS_SQL,
        ):
            con.execute(sql)
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
