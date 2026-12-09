"""Tests for reading repos from git remotes and PRs plus CI from `gh`."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from app.lib.prs.fetch import GhCheckRun, GitHubError, ci_result, pulls_of, repo_folders, repo_slug


class TestRepoSlug:
    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/me/alpha.git",
            "https://github.com/me/alpha",
            "git@github.com:me/alpha.git\n",
            "https://github.com/me/alpha/",
            "ssh://git@github.com/me/alpha.git",
            "https://token@github.com/me/alpha.git",
        ],
    )
    def test_github_urls(self, url: str) -> None:
        assert repo_slug(url) == "me/alpha"

    @pytest.mark.parametrize(
        "url", ["https://gitlab.com/me/alpha.git", "https://gitlab.com/github.com/me/alpha", "C:/repos/alpha"]
    )
    def test_other_hosts_are_ignored(self, url: str) -> None:
        assert repo_slug(url) is None


@pytest.mark.usefixtures("gh")
class TestRepoFolders:
    def test_keeps_only_folders_with_a_github_remote(self, clone: Path, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        folders = repo_folders([str(clone), str(clone), str(plain), str(tmp_path / "gone")])
        assert [(f.cwd, f.repo) for f in folders] == [(str(clone), "me/alpha")]


class TestCiResult:
    def test_verdicts(self) -> None:
        done = GhCheckRun(status="completed", conclusion="success")
        failed = GhCheckRun(status="completed", conclusion="failure")
        running = GhCheckRun(status="queued")
        assert ci_result([]) == "none"
        assert ci_result([done]) == "passed"
        assert ci_result([done, running]) == "pending"
        assert ci_result([running, failed]) == "failed"


@pytest.mark.usefixtures("gh")
class TestPullsOf:
    def test_reads_every_pr_with_its_ci(self) -> None:
        prs = {p.number: p for p in pulls_of("me/alpha")}
        assert sorted(prs) == [1, 2, 3, 4, 5]
        assert (prs[1].ci, prs[2].ci, prs[3].ci, prs[4].ci) == ("passed", "failed", "pending", "none")
        assert prs[4].from_fork and not prs[1].from_fork
        assert prs[1].merged_at == datetime(2026, 12, 1, 13) and prs[2].merged_at is None
        assert prs[1].head_ref == "feature/x" and prs[1].created_at.tzinfo is None

    def test_pages_until_a_short_page(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("app.lib.prs.fetch.CONFIG.page_size", 5)
        assert len(pulls_of("me/alpha")) == 5

    def test_check_runs_on_a_later_page_count(
        self, monkeypatch: pytest.MonkeyPatch, fake_gh: Callable[[list[str]], str]
    ) -> None:
        success = {"status": "completed", "conclusion": "success"}
        failure = {"status": "completed", "conclusion": "failure"}

        def run(args: list[str]) -> str:
            if "/check-runs" in args[2]:
                runs = [success] if args[2].endswith("&page=1") else [failure]
                return json.dumps({"total_count": 2, "check_runs": runs})
            return fake_gh(args)

        monkeypatch.setattr("app.lib.prs.fetch._run", run)
        assert {p.ci for p in pulls_of("me/alpha")} == {"failed"}

    def test_gh_failure_is_a_clean_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(args: list[str]) -> str:
            raise subprocess.CalledProcessError(1, args, stderr="HTTP 404: Not Found")

        monkeypatch.setattr("app.lib.prs.fetch._run", refuse)
        with pytest.raises(GitHubError, match="404"):
            pulls_of("me/missing")

    def test_missing_gh_is_a_clean_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def missing(args: list[str]) -> str:
            raise FileNotFoundError("gh")

        monkeypatch.setattr("app.lib.prs.fetch._run", missing)
        with pytest.raises(GitHubError, match="gh auth login"):
            pulls_of("me/alpha")
