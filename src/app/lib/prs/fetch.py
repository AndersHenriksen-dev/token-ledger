"""Find the GitHub repo behind each session folder, then read that repo's pull requests and CI with `gh`.

Everything that leaves the process (`git` and `gh`) goes through `_run`, so the tests replace one function.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from app.lib.shared.settings import Strict, config_for


class FetchConfig(Strict):
    """Which remote names the repo, the page size, and what counts as failed CI."""

    remote: str
    extra_owners: list[str]
    timeout_seconds: int
    page_size: int
    failed_conclusions: list[str]


CONFIG = config_for(__name__, FetchConfig)

# https://github.com/owner/name(.git), ssh://git@github.com/owner/name and git@github.com:owner/name(.git)
_GITHUB_URL = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|ssh://git@github\.com(?::\d+)?/|git@github\.com:)"
    r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)

CiResult = Literal["passed", "failed", "pending", "none"]


# GitHub answers with dozens of fields and adds more over time; only these are read.
class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GhRepo(_Loose):
    """A repository as GitHub names it."""

    full_name: str


class GhBranch(_Loose):
    """One end of a pull request. `repo` is empty when a fork was deleted."""

    ref: str
    sha: str
    repo: GhRepo | None = None


class GhUser(_Loose):
    """The signed-in GitHub user, from `GET /user`."""

    login: str


class GhPull(_Loose):
    """One pull request from `GET /repos/{repo}/pulls`."""

    number: int
    title: str
    state: str
    created_at: datetime
    closed_at: datetime | None = None
    merged_at: datetime | None = None
    head: GhBranch
    base: GhBranch


class GhCheckRun(_Loose):
    """One check run on a commit. `conclusion` is empty until the run completes."""

    status: str
    conclusion: str | None = None


class GhCheckRuns(_Loose):
    """One page of `GET /repos/{repo}/commits/{sha}/check-runs`."""

    total_count: int
    check_runs: list[GhCheckRun]


@dataclass(frozen=True, slots=True)
class RepoFolder:
    """A session's working folder and the GitHub repo (`owner/name`) it is a clone of."""

    cwd: str
    repo: str


@dataclass(frozen=True, slots=True)
class PullRequest:
    """A pull request with its outcome. Times are naive UTC, like every other ledger table."""

    repo: str
    number: int
    title: str
    state: str
    from_fork: bool
    head_ref: str
    head_sha: str
    created_at: datetime
    merged_at: datetime | None
    closed_at: datetime | None
    ci: CiResult


class GitHubError(RuntimeError):
    """`gh` failed or answered with something unexpected."""


def _run(args: list[str]) -> str:
    """Run a command and return its output. Raises `OSError` or `CalledProcessError` when it fails."""
    done = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", check=True, timeout=CONFIG.timeout_seconds
    )
    return done.stdout


def _naive_utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(tzinfo=None)


def repo_slug(url: str) -> str | None:
    """`owner/name` from a GitHub remote URL, or None for any other host."""
    match = _GITHUB_URL.search(url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def _remote_url(cwd: str) -> str | None:
    if not Path(cwd).is_dir():
        return None
    try:
        return _run(["git", "-C", cwd, "remote", "get-url", CONFIG.remote])
    except (OSError, subprocess.SubprocessError):
        return None


def repo_folders(cwds: Iterable[str]) -> list[RepoFolder]:
    """The GitHub repo of every folder that still exists and has a GitHub remote. Others are left out."""
    folders = []
    for cwd in sorted(set(cwds)):
        url = _remote_url(cwd)
        slug = repo_slug(url) if url else None
        if slug:
            folders.append(RepoFolder(cwd, slug))
    return folders


def _gh_api[T](path: str, shape: type[T]) -> T:
    try:
        raw = _run(["gh", "api", path])
    except OSError as error:
        raise GitHubError(f"could not run gh ({error}). Install the GitHub CLI and run `gh auth login`.") from error
    except subprocess.CalledProcessError as error:
        raise GitHubError(f"gh api {path} failed: {(error.stderr or '').strip()[:300]}") from error
    except subprocess.TimeoutExpired as error:
        raise GitHubError(f"gh api {path} gave no answer in {CONFIG.timeout_seconds} seconds") from error
    try:
        return TypeAdapter(shape).validate_python(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as error:
        raise GitHubError(f"gh api {path} answered in an unexpected shape") from error


def my_owners() -> set[str]:
    """Owners whose repos are mine to measure: the signed-in gh user plus `extra_owners`, lower case.

    Clones of other people's projects (an upstream I read, a library I patched) can have thousands of
    PRs, none of them mine, and reading their CI would take many minutes.
    """
    login = _gh_api("user", GhUser).login
    return {owner.lower() for owner in [login, *CONFIG.extra_owners]}


def ci_result(runs: list[GhCheckRun]) -> CiResult:
    """One verdict for a commit: failed beats pending beats passed. No check runs at all is `none`."""
    if not runs:
        return "none"
    if any(run.conclusion in CONFIG.failed_conclusions for run in runs):
        return "failed"
    if any(run.status != "completed" for run in runs):
        return "pending"
    return "passed"


def _check_runs(repo: str, sha: str) -> list[GhCheckRun]:
    runs: list[GhCheckRun] = []
    page = 1
    while True:
        path = f"repos/{repo}/commits/{sha}/check-runs?per_page={CONFIG.page_size}&page={page}"
        batch = _gh_api(path, GhCheckRuns)
        runs += batch.check_runs
        if not batch.check_runs or len(runs) >= batch.total_count:
            return runs
        page += 1


def _from_fork(pull: GhPull) -> bool:
    """Whether the PR's branch lives in another repo. Compared to the base, so a renamed repo still matches."""
    head, base = pull.head.repo, pull.base.repo
    return head is None or base is None or head.full_name.lower() != base.full_name.lower()


def _pull_request(repo: str, pull: GhPull) -> PullRequest:
    return PullRequest(
        repo=repo,
        number=pull.number,
        title=pull.title,
        state=pull.state,
        from_fork=_from_fork(pull),
        head_ref=pull.head.ref,
        head_sha=pull.head.sha,
        created_at=_naive_utc(pull.created_at),
        merged_at=_naive_utc(pull.merged_at) if pull.merged_at else None,
        closed_at=_naive_utc(pull.closed_at) if pull.closed_at else None,
        ci=ci_result(_check_runs(repo, pull.head.sha)),
    )


def pulls_of(repo: str) -> list[PullRequest]:
    """Every pull request of one repo, open and closed, with the CI result of its last commit.

    GitHub's check-runs endpoint returns only the latest run of each check, so a re-run that passed
    replaces the failure before it.
    """
    pulls: list[GhPull] = []
    page = 1
    while True:
        path = f"repos/{repo}/pulls?state=all&per_page={CONFIG.page_size}&page={page}"
        batch = _gh_api(path, list[GhPull])
        pulls += batch
        if len(batch) < CONFIG.page_size:
            break
        page += 1
    return [_pull_request(repo, pull) for pull in pulls]
