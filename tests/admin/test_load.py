"""The `ledger load-admin` and `ledger reconcile` commands, end to end against the mock."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.lib.admin.client import CONFIG
from app.lib.admin.load import default_range, load_admin, reconcile_ledger
from app.lib.ledger.cli import main

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class TestLoadAdmin:
    def test_summary_and_reconciliation(self, mock_url: str, tmp_path: Path) -> None:
        summary = load_admin("mock", date(2026, 9, 14), date(2026, 9, 16), tmp_path / "l.duckdb", NOW)
        assert "Fjord Analytics (synthetic) (mock): 4 workspaces" in summary
        assert "Admin only" in summary
        assert "Admin only" in reconcile_ledger(tmp_path / "l.duckdb")

    def test_cli_writes_the_dashboard_files(self, mock_url: str, tmp_path: Path) -> None:
        main(["--db", str(tmp_path / "l.duckdb"), "load-admin", "--since", "2026-09-14", "--until", "2026-09-15"])
        names = {p.stem for p in (tmp_path / "dashboard").glob("*.parquet")}
        assert {"company_daily", "company_budgets", "reconciliation", "admin_price_check"} <= names

    def test_backwards_range(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="after"):
            load_admin("mock", date(2026, 9, 2), date(2026, 9, 1), tmp_path / "l.duckdb", NOW)

    def test_mock_not_running_says_how_to_start_it(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(CONFIG.base_urls, "mock", "http://127.0.0.1:9")
        with pytest.raises(SystemExit, match="mock-admin-api"):
            load_admin("mock", date(2026, 9, 1), date(2026, 9, 2), tmp_path / "l.duckdb", NOW)

    def test_reconcile_without_a_ledger(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="load-admin"):
            reconcile_ledger(tmp_path / "missing.duckdb")


def test_default_range_ends_tomorrow() -> None:
    since, until = default_range(date(2026, 12, 9))
    assert until == date(2026, 12, 10) and (until - since).days == 180
