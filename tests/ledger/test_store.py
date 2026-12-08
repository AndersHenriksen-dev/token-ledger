"""Tests for writing the ledger: the tables, the session totals, and that a rerun changes nothing."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.store import write_ledger
from app.lib.transcripts.parse import read_transcripts, transcript_files

FIXTURE = Path(__file__).parents[1] / "fixtures" / "transcripts"
SESSION_A = "aaaaaaaa-0000-0000-0000-000000000001"


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    write_ledger(connection, read_transcripts(transcript_files(FIXTURE), FIXTURE))
    return connection


def count(con: duckdb.DuckDBPyConnection, table: str) -> int:
    row = con.execute(f"SELECT count(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


class TestWriteLedger:
    def test_writes_every_table(self, con: duckdb.DuckDBPyConnection) -> None:
        assert count(con, "transcript_messages") == 5
        assert count(con, "transcript_tool_calls") == 2
        assert count(con, "sessions") == 3
        assert count(con, "prices") > 0

    def test_totals_a_session_from_its_messages(self, con: duckdb.DuckDBPyConnection) -> None:
        row = con.execute(
            "SELECT project, api_calls, unpriced_calls, output_tokens, cost_usd FROM sessions WHERE session_id = ?",
            [SESSION_A],
        ).fetchone()
        assert row is not None
        project, api_calls, unpriced, output, cost = row
        assert (project, api_calls, unpriced, output) == ("alpha", 3, 1, 180)
        assert cost == pytest.approx(0.0048 + 0.01197)

    def test_a_rerun_gives_the_same_tables(self, con: duckdb.DuckDBPyConnection) -> None:
        before = con.execute("SELECT * FROM sessions ORDER BY session_id").fetchall()
        write_ledger(con, read_transcripts(transcript_files(FIXTURE), FIXTURE))
        assert con.execute("SELECT * FROM sessions ORDER BY session_id").fetchall() == before
        assert count(con, "transcript_messages") == 5
