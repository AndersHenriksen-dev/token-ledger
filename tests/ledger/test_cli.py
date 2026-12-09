"""End-to-end test of the `ledger` command on the synthetic transcripts."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.cli import alerts, backfill, load_otel, main, report, waste, weekly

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


class TestWasteAndReportCommands:
    def test_backfill_writes_the_waste_table(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        assert "waste hits" in backfill(FIXTURE, db)
        with duckdb.connect(str(db)) as con:
            assert con.execute("SELECT count(*) FROM waste_hits").fetchone() is not None

    def test_waste_lists_hits(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        assert "USD estimated waste" in waste(db, "30d", datetime(2026, 12, 8))

    def test_weekly_writes_the_last_full_week(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        message = weekly(db, tmp_path / "weekly", None, datetime(2026, 12, 9, 12))
        written = tmp_path / "weekly" / "2026-W49.md"
        assert message == f"Wrote {written}"
        assert "# Claude Code week 2026-W49" in written.read_text(encoding="utf-8")

    def test_weekly_takes_a_week(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        weekly(db, tmp_path, "2026-W50", datetime(2026, 12, 9))
        assert (tmp_path / "2026-W50.md").is_file()

    def test_bad_week_is_a_clean_error(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        with pytest.raises(SystemExit, match="2026-W49"):
            main(["--db", str(db), "weekly", "--week", "soon"])

    def test_alerts_without_limits_says_how_to_set_them(self, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        backfill(FIXTURE, db)
        assert "budget.local.yaml" in alerts(db, tmp_path / "state.json", datetime(2026, 12, 9))


class TestPrCommands:
    def test_load_prs_without_a_ledger_says_so(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="ledger backfill"):
            main(["--db", str(tmp_path / "none.duckdb"), "load-prs"])
