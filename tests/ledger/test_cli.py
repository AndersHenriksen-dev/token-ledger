"""End-to-end test of the `ledger` command on the synthetic transcripts."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.cli import backfill, load_otel, main, report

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


OTEL_FIXTURE = Path(__file__).parents[1] / "fixtures" / "otel"


class TestOtelCommands:
    def test_load_otel_writes_the_tables(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        summary = load_otel(OTEL_FIXTURE, db)
        assert "10 metric points, 7 events, 4 spans" in summary
        assert "Dropped" not in summary and "cumulative" not in summary
        with duckdb.connect(str(db)) as con:
            assert con.execute("SELECT count(*) FROM otel_spans").fetchone() == (4,)

    def test_load_otel_next_to_a_backfill(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        load_otel(OTEL_FIXTURE, db)
        assert "alpha" in report(db, "30d", datetime(2026, 12, 8))

    def test_cumulative_points_are_flagged(self, tmp_path: Path) -> None:
        text = (OTEL_FIXTURE / "metrics.jsonl").read_text(encoding="utf-8")
        (tmp_path / "metrics.jsonl").write_text(
            text.replace('"aggregationTemporality":1', '"aggregationTemporality":2')
        )
        assert "9 metric points are cumulative" in load_otel(tmp_path, tmp_path / "ledger.duckdb")

    def test_missing_folder_says_how_to_start(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="docker compose up"):
            main(["--db", str(tmp_path / "l.duckdb"), "load-otel", "--source", str(tmp_path / "none")])

    def test_telemetry_env_prints_traces_on_request(self, capsys: pytest.CaptureFixture[str]) -> None:
        main(["telemetry-env", "--traces"])
        assert "OTEL_TRACES_EXPORTER" in capsys.readouterr().out
