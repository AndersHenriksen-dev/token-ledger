"""End-to-end test of the `ledger` command on the synthetic transcripts."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.cli import backfill, main, report

FIXTURE = Path(__file__).parents[1] / "fixtures" / "transcripts"


class TestCli:
    def test_backfill_then_report(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        summary = backfill(FIXTURE, db)
        assert "5 API calls" in summary
        assert "No price for claude-future-9: 1 calls" in summary
        text = report(db, "30d", datetime(2026, 12, 8))
        assert "alpha" in text and "beta" not in text

    def test_no_secret_reaches_the_database(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        with duckdb.connect(str(db)) as con:
            for (table,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall():
                dump = repr(con.execute(f"SELECT * FROM {table}").fetchall())
                assert "FAKE_VALUE" not in dump and "PRIVATE" not in dump

    def test_report_without_a_ledger_says_so(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="ledger backfill"):
            main(["--db", str(tmp_path / "none.duckdb"), "report"])

    def test_bad_window_is_a_clean_error(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        with pytest.raises(SystemExit, match="number of days"):
            main(["--db", str(db), "report", "--last", "week"])
