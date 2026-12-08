"""Write the telemetry read from the Collector's files into DuckDB, replacing the `otel_*` tables each run.

Each record goes in with its redacted attributes as JSON, and the typed columns the reports use
are pulled out in SQL, so a new attribute from a new Claude Code version is kept without a code
change. The transcript tables are never touched.
"""

from __future__ import annotations

import json
from typing import Any

import duckdb

from app.lib.shared.tables import replace_table
from app.lib.telemetry.otlp import Scalar, Telemetry

RAW_METRICS_SCHEMA = """
    ts TIMESTAMP, start_ts TIMESTAMP, metric VARCHAR, unit VARCHAR, temporality VARCHAR, value DOUBLE,
    attributes JSON
"""
RAW_EVENTS_SCHEMA = "ts TIMESTAMP, event_name VARCHAR, attributes JSON"
RAW_SPANS_SCHEMA = """
    trace_id VARCHAR, span_id VARCHAR, parent_span_id VARCHAR, name VARCHAR, start_ts TIMESTAMP,
    end_ts TIMESTAMP, status VARCHAR, attributes JSON
"""

# Claude Code sends most numbers as strings, so every typed column goes through TRY_CAST: a value
# that does not parse becomes NULL instead of failing the load.
METRICS_SQL = """
CREATE OR REPLACE TABLE otel_metrics AS
SELECT
    ts, start_ts, metric, unit, temporality, value,
    attributes->>'session.id' AS session_id,
    attributes->>'model' AS model,
    attributes->>'type' AS token_type,
    attributes->>'query_source' AS query_source,
    attributes
FROM raw_metrics
"""
EVENTS_SQL = """
CREATE OR REPLACE TABLE otel_events AS
SELECT
    ts, event_name,
    attributes->>'session.id' AS session_id,
    attributes->>'prompt.id' AS prompt_id,
    attributes->>'request_id' AS request_id,
    attributes->>'model' AS model,
    attributes->>'query_source' AS query_source,
    attributes->>'agent_id' AS agent_id,
    TRY_CAST(attributes->>'cost_usd' AS DOUBLE) AS cost_usd,
    TRY_CAST(attributes->>'duration_ms' AS DOUBLE) AS duration_ms,
    TRY_CAST(attributes->>'input_tokens' AS BIGINT) AS input_tokens,
    TRY_CAST(attributes->>'output_tokens' AS BIGINT) AS output_tokens,
    TRY_CAST(attributes->>'cache_read_tokens' AS BIGINT) AS cache_read_tokens,
    TRY_CAST(attributes->>'cache_creation_tokens' AS BIGINT) AS cache_creation_tokens,
    attributes->>'tool_name' AS tool_name,
    TRY_CAST(attributes->>'success' AS BOOLEAN) AS success,
    attributes->>'error_type' AS error_type,
    TRY_CAST(attributes->>'tool_result_size_bytes' AS BIGINT) AS tool_result_size_bytes,
    attributes
FROM raw_events
"""
SPANS_SQL = """
CREATE OR REPLACE TABLE otel_spans AS
SELECT
    trace_id, span_id, parent_span_id, name, start_ts, end_ts,
    datediff('millisecond', start_ts, end_ts) AS duration_ms,
    status,
    attributes->>'session.id' AS session_id,
    attributes->>'model' AS model,
    attributes->>'tool_name' AS tool_name,
    attributes
FROM raw_spans
"""


def _json(attributes: dict[str, Scalar]) -> str:
    return json.dumps(attributes, sort_keys=True)


def _metric_rows(telemetry: Telemetry) -> list[tuple[Any, ...]]:
    return [
        (p.ts, p.start_ts, p.metric, p.unit, p.temporality, p.value, _json(p.attributes))
        for p in telemetry.metric_points
    ]


def _event_rows(telemetry: Telemetry) -> list[tuple[Any, ...]]:
    return [(e.ts, e.name, _json(e.attributes)) for e in telemetry.events]


def _span_rows(telemetry: Telemetry) -> list[tuple[Any, ...]]:
    return [
        (s.trace_id, s.span_id, s.parent_span_id, s.name, s.start_ts, s.end_ts, s.status, _json(s.attributes))
        for s in telemetry.spans
    ]


def write_telemetry(con: duckdb.DuckDBPyConnection, telemetry: Telemetry) -> None:
    """Replace `otel_metrics`, `otel_events` and `otel_spans` with what was just read."""
    con.execute("BEGIN TRANSACTION")
    try:
        for name, schema, rows, sql in (
            ("raw_metrics", RAW_METRICS_SCHEMA, _metric_rows(telemetry), METRICS_SQL),
            ("raw_events", RAW_EVENTS_SCHEMA, _event_rows(telemetry), EVENTS_SQL),
            ("raw_spans", RAW_SPANS_SCHEMA, _span_rows(telemetry), SPANS_SQL),
        ):
            replace_table(con, name, schema, rows)
            con.execute(sql)
            con.execute(f"DROP TABLE {name}")
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
