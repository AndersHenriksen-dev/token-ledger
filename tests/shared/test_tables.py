"""Tests for rebuilding a DuckDB table in one statement."""

from __future__ import annotations

import duckdb

from app.lib.shared.tables import replace_table


class TestReplaceTable:
    def test_fills_and_replaces(self) -> None:
        con = duckdb.connect()
        replace_table(con, "t", "a INTEGER, b VARCHAR", [(1, "x"), (2, "y")])
        replace_table(con, "t", "a INTEGER, b VARCHAR", [(3, "z")])
        assert con.execute("SELECT a, b FROM t").fetchall() == [(3, "z")]

    def test_no_rows_leaves_an_empty_table(self) -> None:
        con = duckdb.connect()
        replace_table(con, "t", "a INTEGER", [])
        assert con.execute("SELECT count(*) FROM t").fetchone() == (0,)
