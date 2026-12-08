"""Tests for writing telemetry into the `otel_*` tables."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from app.lib.telemetry.otlp import read_telemetry
from app.lib.telemetry.store import write_telemetry

FIXTURE = Path(__file__).parents[1] / "fixtures" / "otel"


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    write_telemetry(connection, read_telemetry(FIXTURE))
    return connection


class TestWriteTelemetry:
    def test_typed_event_columns(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(
            "SELECT session_id, sum(cost_usd), sum(input_tokens), sum(cache_read_tokens) FROM otel_events "
            "WHERE event_name = 'api_request' GROUP BY 1 ORDER BY 1"
        ).fetchall()
        assert rows == [("sess-a", 0.3, 1500, 40000), ("sess-b", 0.1, 500, 9000)]

    def test_tool_results(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(
            "SELECT tool_name, success, error_type, tool_result_size_bytes FROM otel_events "
            "WHERE event_name = 'tool_result' ORDER BY ts"
        ).fetchall()
        assert rows == [("Bash", True, None, 25000), ("Read", False, "Error:ENOENT", None)]

    def test_metrics_split_by_token_type(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(
            "SELECT token_type, value FROM otel_metrics WHERE metric = 'claude_code.token.usage' ORDER BY value"
        ).fetchall()
        assert rows == [("output", 800), ("input", 1200), ("cacheCreation", 5000), ("cacheRead", 40000)]

    def test_spans_keep_the_tree_and_durations(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(
            "SELECT name, parent_span_id, duration_ms, status FROM otel_spans ORDER BY start_ts"
        ).fetchall()
        assert rows[0] == ("claude_code.interaction", None, 30000, "unset")
        assert rows[-1] == ("claude_code.tool.execution", "eee19b7ec3c1b176", 2000, "error")

    def test_rerun_gives_the_same_tables_and_leaves_others_alone(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute("CREATE TABLE transcript_messages AS SELECT 1 AS x")
        before = con.execute("SELECT * FROM otel_events ORDER BY ts").fetchall()
        write_telemetry(con, read_telemetry(FIXTURE))
        assert con.execute("SELECT * FROM otel_events ORDER BY ts").fetchall() == before
        assert con.execute("SELECT x FROM transcript_messages").fetchall() == [(1,)]
        tables = {name for (name,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        assert not {"raw_metrics", "raw_events", "raw_spans"} & tables
