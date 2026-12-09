"""Find wasted tokens in the transcript tables with the six fixed rules from the spec.

Each rule is one SQL query over `transcript_messages`, `transcript_tool_calls` and `prices`, and
each hit carries an estimated wasted cost in USD at API list price. The estimates are deliberately
simple and stated in the config file next to each threshold, so a reader can redo one by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import duckdb

from app.lib.shared.settings import Strict, config_for
from app.lib.shared.tables import replace_table


class RepeatedRead(Strict):
    """Same file read too often in one session."""

    tools: list[str]
    min_reads: int


class TestReruns(Strict):
    """Test runner started too often in one session."""

    programs: list[str]
    min_runs: int


class HugeOutput(Strict):
    """A single tool result that is too big."""

    max_bytes: int


class LowCacheHit(Strict):
    """A long session that reads too little from the prompt cache."""

    min_share: float
    min_calls: int


class ErrorLoop(Strict):
    """The same tool failing again and again in a row."""

    min_failures: int


class ExpensiveSubagent(Strict):
    """A subagent on an expensive model that wrote little."""

    model_prefix: str
    min_output_tokens: int
    cheaper_price_key: str


class RulesConfig(Strict):
    """Every rule's threshold, the shared token estimate, and one fix per rule."""

    bytes_per_token: float
    max_calls_in_context: int
    repeated_read: RepeatedRead
    test_reruns: TestReruns
    huge_output: HugeOutput
    low_cache_hit: LowCacheHit
    error_loop: ErrorLoop
    expensive_subagent: ExpensiveSubagent
    fixes: dict[str, str]


CONFIG = config_for(__name__, RulesConfig)

WASTE_SCHEMA = "rule VARCHAR, session_id VARCHAR, ts TIMESTAMP, occurrences BIGINT, detail VARCHAR, wasted_usd DOUBLE"

# What one token of tool output costs once it is in the conversation: one cache write on the next
# call, then one cache read on each call after that, capped at max_calls_in_context. A tool call on
# the last message of a conversation never reaches the model, so it costs nothing.
_TOOL_COST_CTE = """
msg AS (
    SELECT
        m.message_id, m.session_id, m.agent_id, m.ts, m.cost_usd, p.cache_write_5m, p.cache_read,
        least(
            count(*) OVER (
                PARTITION BY m.session_id, coalesce(m.agent_id, '') ORDER BY m.ts, m.message_id
                ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING
            ),
            $max_calls
        ) AS later_calls
    FROM transcript_messages m
    LEFT JOIN prices p ON p.model_prefix = m.price_key
),
tools AS (
    SELECT
        t.tool_use_id, t.session_id, t.message_id, t.ts, t.tool_name, t.file_path, t.program,
        coalesce(t.result_bytes, 0) / $bytes_per_token AS result_tokens,
        coalesce(t.is_error, false) AS failed,
        coalesce(msg.agent_id, '') AS context_id,
        coalesce(
            CASE WHEN msg.later_calls = 0 THEN 0
                 ELSE msg.cache_write_5m + msg.cache_read * (msg.later_calls - 1) END,
            0
        ) / 1e6 AS usd_per_token
    FROM transcript_tool_calls t
    LEFT JOIN msg USING (message_id)
)
"""

_REPEATED_READ_SQL = """
reads AS (
    SELECT
        session_id, file_path, ts, result_tokens * usd_per_token AS usd,
        row_number() OVER (PARTITION BY session_id, file_path ORDER BY ts, tool_use_id) AS n
    FROM tools
    WHERE list_contains($read_tools, tool_name) AND file_path IS NOT NULL
)
SELECT
    'repeated_read', session_id, min(ts), max(n),
    regexp_extract(file_path, '[^/\\\\]+$'),
    sum(CASE WHEN n >= $min_reads THEN usd ELSE 0 END)
FROM reads
GROUP BY session_id, file_path
HAVING max(n) >= $min_reads
"""

_TEST_RERUNS_SQL = """
runs AS (
    SELECT
        session_id, program, ts, result_tokens * usd_per_token AS usd,
        row_number() OVER (PARTITION BY session_id, program ORDER BY ts, tool_use_id) AS n
    FROM tools
    WHERE list_contains($test_programs, program)
)
SELECT
    'test_reruns', session_id, min(ts), max(n), program,
    sum(CASE WHEN n >= $min_runs THEN usd ELSE 0 END)
FROM runs
GROUP BY session_id, program
HAVING max(n) >= $min_runs
"""

_HUGE_OUTPUT_SQL = """
big AS (SELECT * FROM tools WHERE result_tokens * $bytes_per_token > $max_bytes)
SELECT
    'huge_output', session_id, min(ts), count(*), coalesce(program, tool_name),
    sum((result_tokens - $max_bytes / $bytes_per_token) * usd_per_token)
FROM big
GROUP BY session_id, coalesce(program, tool_name)
"""

# The shortfall is priced at the gap between a fresh input token and a cache read, averaged over
# the session's messages by prompt size.
_LOW_CACHE_HIT_SQL = """
per_session AS (
    SELECT
        m.session_id, min(m.ts) AS ts, count(*) AS calls,
        sum(m.cache_read_tokens) AS cache_read,
        sum(m.input_tokens + m.cache_read_tokens + m.cache_write_5m_tokens + m.cache_write_1h_tokens) AS prompt,
        sum((m.input_tokens + m.cache_read_tokens + m.cache_write_5m_tokens + m.cache_write_1h_tokens)
            * (p.input - p.cache_read)) / nullif(prompt, 0) AS rate_gap
    FROM transcript_messages m
    LEFT JOIN prices p ON p.model_prefix = m.price_key
    GROUP BY m.session_id
)
SELECT
    'low_cache_hit', session_id, ts, calls,
    printf('%d%% cache reads', CAST(round(100 * cache_read / prompt) AS INTEGER)),
    ($min_share * prompt - cache_read) * coalesce(rate_gap, 0) / 1e6
FROM per_session
WHERE calls > $min_calls AND prompt > 0 AND cache_read < $min_share * prompt
"""

# Gaps and islands: within one conversation, consecutive failures of the same tool share a value
# of `n - k`. The first failure in a run told the model something, so only the calls after it count.
_ERROR_LOOP_SQL = """
ordered AS (
    SELECT *, row_number() OVER (PARTITION BY session_id, context_id ORDER BY ts, tool_use_id) AS n
    FROM tools
),
failures AS (
    SELECT
        *, n - row_number() OVER (PARTITION BY session_id, context_id, tool_name, failed ORDER BY n) AS island
    FROM ordered
),
runs AS (
    SELECT
        session_id, context_id, tool_name, island, min(ts) AS ts, count(*) AS failures,
        list(message_id ORDER BY n)[2:] AS later_messages
    FROM failures
    WHERE failed
    GROUP BY session_id, context_id, tool_name, island
    HAVING count(*) >= $min_failures
),
run_messages AS (
    SELECT DISTINCT session_id, context_id, tool_name, island, unnest(later_messages) AS message_id FROM runs
),
run_cost AS (
    SELECT r.session_id, r.context_id, r.tool_name, r.island, coalesce(sum(m.cost_usd), 0) AS usd
    FROM run_messages r
    LEFT JOIN transcript_messages m USING (message_id)
    GROUP BY ALL
)
SELECT 'error_loop', session_id, ts, failures, tool_name, usd
FROM runs
JOIN run_cost USING (session_id, context_id, tool_name, island)
"""

# Fast mode calls are left out: their cost carries a multiplier the cheaper model's rates do not.
_EXPENSIVE_SUBAGENT_SQL = """
cheaper AS (SELECT * FROM prices WHERE model_prefix = $cheaper_price_key),
agents AS (
    SELECT
        m.session_id, min(m.ts) AS ts, count(*) AS calls, any_value(m.model) AS model,
        sum(m.output_tokens) AS output_tokens,
        coalesce(sum(m.cost_usd), 0) AS cost_usd,
        sum(m.input_tokens * c.input + m.output_tokens * c.output + m.cache_read_tokens * c.cache_read
            + m.cache_write_5m_tokens * c.cache_write_5m + m.cache_write_1h_tokens * c.cache_write_1h) / 1e6
            AS cheaper_usd
    FROM transcript_messages m
    CROSS JOIN cheaper c
    WHERE m.is_sidechain AND starts_with(m.price_key, $model_prefix) AND coalesce(m.speed, '') <> 'fast'
    GROUP BY m.session_id, coalesce(m.agent_id, '')
)
SELECT 'expensive_subagent', session_id, ts, calls, model, greatest(cost_usd - cheaper_usd, 0)
FROM agents
WHERE output_tokens < $min_output_tokens
"""


@dataclass(frozen=True, slots=True)
class WasteHit:
    """One rule firing in one session, with what it is estimated to have cost."""

    rule: str
    session_id: str
    ts: datetime
    occurrences: int
    detail: str
    wasted_usd: float


def _queries(config: RulesConfig) -> list[tuple[str, dict[str, Any]]]:
    """Each rule's SQL and the parameters it uses, all taken from the config."""
    shared = {"max_calls": config.max_calls_in_context, "bytes_per_token": config.bytes_per_token}
    read, tests, huge = config.repeated_read, config.test_reruns, config.huge_output
    cache, loop, agent = config.low_cache_hit, config.error_loop, config.expensive_subagent
    return [
        (_TOOL_COST_CTE + "," + _REPEATED_READ_SQL, shared | {"read_tools": read.tools, "min_reads": read.min_reads}),
        (
            _TOOL_COST_CTE + "," + _TEST_RERUNS_SQL,
            shared | {"test_programs": tests.programs, "min_runs": tests.min_runs},
        ),
        (_TOOL_COST_CTE + "," + _HUGE_OUTPUT_SQL, shared | {"max_bytes": huge.max_bytes}),
        (_LOW_CACHE_HIT_SQL, {"min_share": cache.min_share, "min_calls": cache.min_calls}),
        (_TOOL_COST_CTE + "," + _ERROR_LOOP_SQL, shared | {"min_failures": loop.min_failures}),
        (
            _EXPENSIVE_SUBAGENT_SQL,
            {
                "cheaper_price_key": agent.cheaper_price_key,
                "model_prefix": agent.model_prefix,
                "min_output_tokens": agent.min_output_tokens,
            },
        ),
    ]


def find_waste(con: duckdb.DuckDBPyConnection, config: RulesConfig = CONFIG) -> list[WasteHit]:
    """Run every rule over the ledger, most expensive hit first."""
    hits = [WasteHit(*row) for sql, params in _queries(config) for row in con.execute("WITH " + sql, params).fetchall()]
    return sorted(hits, key=lambda hit: (-hit.wasted_usd, hit.rule, hit.session_id, hit.detail))


def write_waste(con: duckdb.DuckDBPyConnection, config: RulesConfig = CONFIG) -> list[WasteHit]:
    """Replace the `waste_hits` table with a fresh run of every rule, and return the hits."""
    hits = find_waste(con, config)
    rows = [(h.rule, h.session_id, h.ts, h.occurrences, h.detail, h.wasted_usd) for h in hits]
    replace_table(con, "waste_hits", WASTE_SCHEMA, rows)
    return hits
