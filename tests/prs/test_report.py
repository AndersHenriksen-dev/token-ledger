"""Tests for the cost per PR report."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.cli import load_prs, main
from app.lib.prs.fetch import RepoFolder, pulls_of, repo_folders
from app.lib.prs.report import format_pr_report, pr_report
from app.lib.prs.store import write_prs


def _folders(clone: Path) -> list[RepoFolder]:
    return [RepoFolder(str(clone), "me/alpha")]


def _loaded(ledger: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    cwds = [cwd for (cwd,) in ledger.execute("SELECT cwd FROM sessions").fetchall()]
    write_prs(ledger, repo_folders(cwds), pulls_of("me/alpha"))
    return ledger


class TestPrReport:
    def test_numbers(self, ledger: duckdb.DuckDBPyConnection, clone: Path, gh: None) -> None:
        report = pr_report(_loaded(ledger), datetime(2026, 11, 1))
        assert [p.number for p in report.prs] == [5, 3, 1, 2, 4]
        assert report.total_cost_usd == 9.0 and report.unlinked_cost_usd == 3.0

    def test_text(self, ledger: duckdb.DuckDBPyConnection, clone: Path, gh: None) -> None:
        text = format_pr_report(pr_report(_loaded(ledger), datetime(2026, 11, 1)))
        assert "alpha#1 " in text and "me/alpha" not in text and "merged  passed" in text
        assert "5 PRs: 1 merged (20%), 1 merged with CI passed (20%)." in text
        assert "Median cost per merged PR with sessions: 2.00." in text
        assert "Cost not linked to any PR: 3.00 (33% of the window)." in text
        assert "Linked through git or gh commands, not the transcript's branch: 50%." in text

    def test_window_leaves_older_prs_out(self, ledger: duckdb.DuckDBPyConnection, clone: Path, gh: None) -> None:
        text = format_pr_report(pr_report(_loaded(ledger), datetime(2026, 12, 2)))
        assert "No PRs opened in this window." in text


class TestCommands:
    def test_backfill_load_prs_then_report(
        self, transcripts: Path, tmp_path: Path, gh: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        db = tmp_path / "ledger.duckdb"
        main(["--db", str(db), "backfill", "--source", str(transcripts)])
        main(["--db", str(db), "load-prs"])
        loaded = capsys.readouterr().out
        assert "Found 1 GitHub repos in 3 folders (2 gone or not on GitHub); read 1 that are mine." in loaded
        assert "Wrote 5 PRs. 3 sessions worked on 3 of them." in loaded
        assert (tmp_path / "dashboard" / "pr_costs.parquet").is_file()
        main(["--db", str(db), "prs", "--last", "36500d"])
        assert "alpha#3" in capsys.readouterr().out

    def test_one_failing_repo_does_not_stop_the_rest(
        self, transcripts: Path, tmp_path: Path, clone: Path, gh: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("app.lib.ledger.cli.repo_folders", lambda _: [RepoFolder("x", "me/gone"), *_folders(clone)])
        db = tmp_path / "ledger.duckdb"
        main(["--db", str(db), "backfill", "--source", str(transcripts)])
        summary = load_prs(db)
        assert "Wrote 5 PRs." in summary and "Skipped me/gone" in summary

    def test_repos_of_other_owners_are_not_read(
        self, transcripts: Path, tmp_path: Path, clone: Path, gh: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        upstream = [RepoFolder("y", "upstream/big"), *_folders(clone)]
        monkeypatch.setattr("app.lib.ledger.cli.repo_folders", lambda _: upstream)
        db = tmp_path / "ledger.duckdb"
        main(["--db", str(db), "backfill", "--source", str(transcripts)])
        summary = load_prs(db)
        assert "Found 2 GitHub repos" in summary and "read 1 that are mine" in summary
        assert "upstream/big" not in summary

    def test_extra_owners_are_read(
        self, transcripts: Path, tmp_path: Path, clone: Path, gh: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("app.lib.prs.fetch.CONFIG.extra_owners", ["Upstream"])
        monkeypatch.setattr("app.lib.ledger.cli.repo_folders", lambda _: [RepoFolder("y", "upstream/big")])
        db = tmp_path / "ledger.duckdb"
        main(["--db", str(db), "backfill", "--source", str(transcripts)])
        with pytest.raises(SystemExit, match="upstream/big"):
            load_prs(db)

    def test_report_before_load_prs_says_so(self, transcripts: Path, tmp_path: Path) -> None:
        db = tmp_path / "ledger.duckdb"
        main(["--db", str(db), "backfill", "--source", str(transcripts)])
        with pytest.raises(SystemExit, match="load-prs"):
            main(["--db", str(db), "prs"])
