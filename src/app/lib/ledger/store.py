"""Write what was read from the transcripts into DuckDB, replacing the tables each run.

Every table is rebuilt from scratch, so running the backfill twice gives the same ledger.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import duckdb

from app.lib.ledger.prices import PRICES, PriceTable, price_call
from app.lib.transcripts.parse import Transcripts

PRICES_SCHEMA = """
    model_prefix VARCHAR, input DOUBLE, output DOUBLE, cache_read DOUBLE,
    cache_write_5m DOUBLE, cache_write_1h DOUBLE, fast_multiplier DOUBLE
"""
MESSAGES_SCHEMA = """
    message_id VARCHAR, session_id VARCHAR, request_id VARCHAR, ts TIMESTAMP, model VARCHAR,
    is_sidechain BOOLEAN, agent_id VARCHAR, speed VARCHAR, input_tokens BIGINT, output_tokens BIGINT,
    cache_read_tokens BIGINT, cache_write_5m_tokens BIGINT, cache_write_1h_tokens BIGINT,
    price_key VARCHAR, cost_usd DOUBLE
"""
TOOL_CALLS_SCHEMA = """
    tool_use_id VARCHAR, session_id VARCHAR, message_id VARCHAR, ts TIMESTAMP, tool_name VARCHAR,
    file_path VARCHAR, program VARCHAR, input_bytes BIGINT, result_bytes BIGINT, is_error BOOLEAN
"""
SESSION_PLACES_SCHEMA = "session_id VARCHAR, project VARCHAR, cwd VARCHAR, git_branch VARCHAR"

# One row per session: where it ran, when, and what it cost. Built in SQL from the two tables
# above so a session's totals can never disagree with its messages.
SESSIONS_SQL = """
CREATE OR REPLACE TABLE sessions AS
SELECT
    p.session_id, p.project, p.cwd, p.git_branch,
    min(m.ts) AS started_at, max(m.ts) AS ended_at,
    count(m.message_id) AS api_calls,
    count(m.message_id) - count(m.cost_usd) AS unpriced_calls,
    coalesce(sum(m.input_tokens), 0) AS input_tokens,
    coalesce(sum(m.output_tokens), 0) AS output_tokens,
    coalesce(sum(m.cache_read_tokens), 0) AS cache_read_tokens,
    coalesce(sum(m.cache_write_5m_tokens + m.cache_write_1h_tokens), 0) AS cache_write_tokens,
    coalesce(sum(m.cost_usd), 0) AS cost_usd
FROM session_places p
LEFT JOIN transcript_messages m USING (session_id)
GROUP BY ALL
"""


def _replace_table(con: duckdb.DuckDBPyConnection, name: str, schema: str, rows: Sequence[tuple[Any, ...]]) -> None:
    """Recreate a table and fill it in one statement.

    Rows go in as one list per column and come back out through `unnest`, which DuckDB runs as a
    single vectorised insert; `executemany` would take minutes on a year of transcripts.
    """
    con.execute(f"CREATE OR REPLACE TABLE {name} ({schema})")
    if not rows:
        return
    columns = list(zip(*rows, strict=True))
    unnests = ", ".join(f"unnest(${index + 1})" for index in range(len(columns)))
    con.execute(f"INSERT INTO {name} SELECT {unnests}", [list(column) for column in columns])


def _price_rows(table: PriceTable) -> list[tuple[Any, ...]]:
    return [
        (key, p.input, p.output, p.cache_read, p.cache_write_5m, p.cache_write_1h, p.fast_multiplier)
        for key, p in sorted(table.models.items())
    ]


def _message_rows(transcripts: Transcripts, table: PriceTable) -> list[tuple[Any, ...]]:
    rows = []
    for c in transcripts.api_calls:
        priced = price_call(c, table)
        rows.append(
            (
                c.message_id,
                c.session_id,
                c.request_id,
                c.timestamp,
                c.model,
                c.is_sidechain,
                c.agent_id,
                c.speed,
                c.input_tokens,
                c.output_tokens,
                c.cache_read_tokens,
                c.cache_write_5m_tokens,
                c.cache_write_1h_tokens,
                priced.price_key,
                priced.cost_usd,
            )
        )
    return rows


def _tool_rows(transcripts: Transcripts) -> list[tuple[Any, ...]]:
    return [
        (
            t.tool_use_id,
            t.session_id,
            t.message_id,
            t.timestamp,
            t.tool_name,
            t.file_path,
            t.program,
            t.input_bytes,
            t.result_bytes,
            t.is_error,
        )
        for t in transcripts.tool_calls
    ]


def write_ledger(con: duckdb.DuckDBPyConnection, transcripts: Transcripts, table: PriceTable = PRICES) -> None:
    """Replace the price, transcript and session tables with what was just read."""
    con.execute("BEGIN TRANSACTION")
    try:
        _replace_table(con, "prices", PRICES_SCHEMA, _price_rows(table))
        _replace_table(con, "transcript_messages", MESSAGES_SCHEMA, _message_rows(transcripts, table))
        _replace_table(con, "transcript_tool_calls", TOOL_CALLS_SCHEMA, _tool_rows(transcripts))
        places = [(s.session_id, s.project, s.cwd, s.git_branch) for s in transcripts.sessions]
        _replace_table(con, "session_places", SESSION_PLACES_SCHEMA, places)
        con.execute(SESSIONS_SQL)
        con.execute("DROP TABLE session_places")
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
