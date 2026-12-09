"""A small ledger and a fake `git` and `gh`, shared by the PR tests.

One repo, `me/alpha`, cloned at `<tmp>/alpha`. Each assistant message costs exactly $1 (40,000 output
tokens of claude-opus-4-5 at $25 per million). The timeline:

- 10:00 on main, 11:00 and 12:00 on feature/x: PR 1 (feature/x) merges at 13:00 with CI passed.
- 14:00 on feature/x again: after PR 1 closed, so it belongs to PR 3, opened later on the same branch.
- 15:00 on feature/y, in a folder that is gone: no repo, so no PR.
- PR 2 (feature/z) has no local work, failed CI and was closed without merging.
- PR 4 comes from a fork's `main`, so my own work on `main` must not be linked to it.
- Session s4 starts in `<tmp>`, which is not a repo, so every line says `HEAD`. At 16:00 it runs
  `cd alpha && git switch -c feature/w`, works in alpha at 17:00, pushes at 18:00 and switches back
  to main at 19:00. PR 5 (feature/w) is opened at 18:30: 16:00 to 18:00 belong to it, 19:00 does not.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb
import pytest

from app.lib.ledger.store import write_ledger
from app.lib.transcripts.parse import read_transcripts, transcript_files

REPO = "me/alpha"


def _line(session: str, cwd: str, branch: str, hour: int, command: str | None = None) -> dict[str, Any]:
    content = [{"type": "tool_use", "id": f"tu_{session}_{hour}", "name": "Bash", "input": {"command": command}}]
    return {
        "type": "assistant",
        "sessionId": session,
        "cwd": cwd,
        "gitBranch": branch,
        "timestamp": f"2026-12-01T{hour:02d}:00:00Z",
        "message": {
            "id": f"msg_{session}_{hour}",
            "model": "claude-opus-4-5",
            "usage": {"output_tokens": 40_000},
            "content": content if command else [],
        },
    }


def _pull(
    number: int, ref: str, created: str, merged: str | None, closed: str | None, head_repo: str = REPO
) -> dict[str, Any]:
    state = "closed" if closed else "open"
    head = {"ref": ref, "sha": f"sha{number}", "repo": {"full_name": head_repo}}
    return {
        "number": number,
        "title": f"PR {number}",
        "state": state,
        "created_at": created,
        "merged_at": merged,
        "closed_at": closed,
        "head": head,
        "base": {"ref": "main", "sha": "base", "repo": {"full_name": REPO}},
        "user": {"login": "me"},
    }


PULLS = [
    _pull(5, "feature/w", "2026-12-01T18:30:00Z", None, None),
    _pull(4, "main", "2026-12-01T08:00:00Z", None, None, head_repo="stranger/alpha"),
    _pull(3, "feature/x", "2026-12-01T16:00:00Z", None, None),
    _pull(2, "feature/z", "2026-12-01T09:00:00Z", None, "2026-12-01T09:30:00Z"),
    _pull(1, "feature/x", "2026-12-01T11:30:00Z", "2026-12-01T13:00:00Z", "2026-12-01T13:00:00Z"),
]
CHECKS = {
    "sha1": [{"status": "completed", "conclusion": "success"}, {"status": "completed", "conclusion": "skipped"}],
    "sha2": [{"status": "completed", "conclusion": "failure"}],
    "sha3": [{"status": "in_progress", "conclusion": None}],
    "sha4": [],
    "sha5": [{"status": "completed", "conclusion": "success"}],
}


def fake_run(clone: Path) -> Callable[[list[str]], str]:
    """A stand-in for `_run` that answers like git and gh would for the timeline above."""

    def run(args: list[str]) -> str:
        if args[:2] == ["git", "-C"]:
            if Path(args[2]) == clone:
                return "git@github.com:me/alpha.git\n"
            raise subprocess.CalledProcessError(2, args, stderr="No such remote")
        path = args[2]
        if path == "user":
            return json.dumps({"login": "Me"})
        if path.startswith(f"repos/{REPO}/pulls"):
            return json.dumps(PULLS if path.endswith("&page=1") else [])
        if "/check-runs" in path:
            sha = path.split("/commits/")[1].split("/")[0]
            return json.dumps({"total_count": len(CHECKS[sha]), "check_runs": CHECKS[sha]})
        raise subprocess.CalledProcessError(1, args, stderr="gh: Not Found (HTTP 404)")

    return run


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    folder = tmp_path / "alpha"
    folder.mkdir()
    return folder


@pytest.fixture
def transcripts(tmp_path: Path, clone: Path) -> Path:
    source = tmp_path / "projects"
    (source / "alpha").mkdir(parents=True)
    lines = [
        _line("s1", str(clone), "main", 10),
        _line("s1", str(clone), "feature/x", 11),
        _line("s1", str(clone), "feature/x", 12),
        _line("s2", str(clone), "feature/x", 14),
        _line("s3", str(tmp_path / "gone"), "feature/y", 15),
        _line("s4", str(tmp_path), "HEAD", 16, "cd alpha && git switch -c feature/w"),
        _line("s4", str(clone), "HEAD", 17),
        _line("s4", str(clone), "HEAD", 18, 'git add -A && git commit -m "w" && git push -u origin feature/w'),
        _line("s4", str(clone), "HEAD", 19, "git switch main"),
    ]
    by_session: dict[str, list[str]] = {}
    for line in lines:
        by_session.setdefault(line["sessionId"], []).append(json.dumps(line))
    for session, rows in by_session.items():
        (source / "alpha" / f"{session}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return source


@pytest.fixture
def fake_gh(clone: Path) -> Callable[[list[str]], str]:
    return fake_run(clone)


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch, fake_gh: Callable[[list[str]], str]) -> None:
    monkeypatch.setattr("app.lib.prs.fetch._run", fake_gh)


@pytest.fixture
def ledger(transcripts: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    write_ledger(con, read_transcripts(transcript_files(transcripts), transcripts))
    return con
