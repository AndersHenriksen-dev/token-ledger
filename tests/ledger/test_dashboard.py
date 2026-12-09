"""Tests for the dashboard's Parquet files, and that every Grafana query runs on them."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.cli import backfill, load_otel
from app.lib.ledger.dashboard import export_dashboard_data
from app.lib.shared.settings import REPO_ROOT

FIXTURES = Path(__file__).parents[1] / "fixtures"
DASHBOARD = REPO_ROOT / "grafana" / "dashboards" / "token-ledger.json"
# What the plugin turns `$__timeFilter(col)` into, widened so every fixture row is in range.
TIME_FILTER = re.compile(r"\$__timeFilter\(([\w.]+)\)")


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("ledger") / "ledger.duckdb"
    backfill(FIXTURES / "transcripts", db)
    load_otel(FIXTURES / "otel", db)
    return db.parent / "dashboard"


def _queries() -> list[tuple[str, str]]:
    panels = json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]
    return [(p["title"], t["rawSql"]) for p in panels for t in p.get("targets", [])]


class TestExport:
    def test_every_table_is_written_without_private_columns(self, files: Path) -> None:
        names = sorted(path.stem for path in files.glob("*.parquet"))
        assert names == ["otel_events", "otel_metrics", "otel_spans", "sessions", "transcript_messages", "waste_hits"]
        columns = {c for (c, *_) in duckdb.sql(f"DESCRIBE SELECT * FROM '{files / 'sessions.parquet'}'").fetchall()}
        assert "cwd" not in columns and "project" in columns
        assert not list(files.glob("*.tmp"))

    def test_missing_tables_are_skipped(self, tmp_path: Path) -> None:
        con = duckdb.connect()
        con.execute("CREATE TABLE sessions AS SELECT 1 AS session_id, 'x' AS cwd")
        assert export_dashboard_data(con, tmp_path) == ["sessions"]


class TestDashboardQueries:
    def test_panels_have_queries(self) -> None:
        assert len(_queries()) >= 10

    def test_targets_use_the_plugins_numeric_format(self) -> None:
        panels = json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]
        # The plugin rejects "table": its query struct holds the format as a number.
        assert {t["format"] for p in panels for t in p.get("targets", [])} == {1}

    @pytest.mark.parametrize(("title", "sql"), _queries())
    def test_no_huge_integers(self, files: Path, title: str, sql: str) -> None:
        # The plugin cannot scan DuckDB's HUGEINT, which a sum of BIGINTs returns, so sums are cast back.
        runnable = TIME_FILTER.sub(r"\1 BETWEEN TIMESTAMP '2000-01-01' AND TIMESTAMP '2100-01-01'", sql)
        types = duckdb.sql(runnable.replace("/ledger/", f"{files.as_posix()}/")).types
        assert "HUGEINT" not in [str(t) for t in types], title

    @pytest.mark.parametrize(("title", "sql"), _queries())
    def test_query_runs_on_the_fixtures(self, files: Path, title: str, sql: str) -> None:
        runnable = TIME_FILTER.sub(r"\1 BETWEEN TIMESTAMP '2000-01-01' AND TIMESTAMP '2100-01-01'", sql)
        rows = duckdb.sql(runnable.replace("/ledger/", f"{files.as_posix()}/")).fetchall()
        assert rows, f"{title} returned no rows"


class TestRobustness:
    def test_path_with_a_quote(self, tmp_path: Path) -> None:
        con = duckdb.connect()
        con.execute("CREATE TABLE otel_spans AS SELECT 1 AS span_id, '{}'::JSON AS attributes")
        out = tmp_path / "o'brien"
        assert export_dashboard_data(con, out) == ["otel_spans"]
        assert (out / "otel_spans.parquet").is_file()

    def test_locked_file_warns_instead_of_failing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*_: object) -> None:
            raise PermissionError("in use")

        monkeypatch.setattr("app.lib.ledger.dashboard.os.replace", refuse)
        monkeypatch.setattr("app.lib.ledger.dashboard.CONFIG.replace_wait_seconds", 0)
        summary = backfill(FIXTURES / "transcripts", tmp_path / "ledger.duckdb")
        assert "5 API calls" in summary and "Dashboard files not refreshed" in summary
        assert not list((tmp_path / "dashboard").glob("*.tmp"))
