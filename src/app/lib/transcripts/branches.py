"""Read which branch a shell command put the session on, for sessions whose transcript says only `HEAD`.

A session started in a folder that is not a repo records `gitBranch: HEAD` on every line, even after
it moves into a repo and works on a branch. The branch then shows only in its git and gh commands.
Only the folder, the branch name and a `--repo owner/name` leave this module; every other argument
is read and dropped.
"""

from __future__ import annotations

import ntpath
import posixpath
import re
import shlex
from dataclasses import dataclass

from app.lib.shared.settings import Strict, config_for


class BranchConfig(Strict):
    """Which commands change folder, and the git options that take a value."""

    cd_commands: list[str]
    push_options_with_value: list[str]
    max_branch_length: int


CONFIG = config_for(__name__, BranchConfig)

_OPERATORS = set(";&|")
# A heredoc body (often a commit message) is text, not commands, so it is cut before parsing.
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
_SAFE_BRANCH = re.compile(r"^[\w./+-]+$")
_SAFE_REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
_COMMIT_ID = re.compile(r"^[0-9a-f]{7,40}$")
_GIT_BASH_DRIVE = re.compile(r"^/([A-Za-z])(/.*)?$")


@dataclass(frozen=True, slots=True)
class BranchMove:
    """The session is on `branch` in `folder` from this command on. `repo` is set when gh named it."""

    folder: str
    branch: str
    repo: str | None = None


def _is_windows(path: str) -> bool:
    return "\\" in path or ":" in path[:3]


def resolve_folder(cwd: str, target: str) -> str | None:
    """Where `cd target` lands from `cwd`, written the way `cwd` is (Windows or POSIX).

    None when the target depends on the shell (`~`, a variable), which this module cannot know.
    """
    if not target or target[0] in "~$%" or "$" in target:
        return None
    if _is_windows(cwd):
        drive = _GIT_BASH_DRIVE.match(target)
        if drive:  # Git Bash spells C:\x as /c/x.
            target = f"{drive.group(1).upper()}:{drive.group(2) or '/'}"
        return ntpath.normpath(ntpath.join(cwd, target))
    return posixpath.normpath(posixpath.join(cwd, target))


def _segments(command: str) -> list[list[str]]:
    """The words of each simple command, split on `;`, `&&`, `||`, `|` and new lines outside quotes."""
    segments: list[list[str]] = []
    for line in _HEREDOC.sub("<<", command).splitlines():
        lexer = shlex.shlex(line, posix=False, punctuation_chars=";&|")
        lexer.whitespace_split = True
        try:
            tokens = list(lexer)
        except ValueError:
            continue
        current: list[str] = []
        for token in tokens:
            if set(token) <= _OPERATORS:
                segments.append(current)
                current = []
            else:
                current.append(token.strip("\"'"))
        segments.append(current)
    return [segment for segment in segments if segment]


def _branch(name: str) -> str | None:
    name = name.removeprefix("+").removeprefix("refs/heads/")
    ok = (
        name
        and name != "HEAD"
        and not name.startswith("-")
        and len(name) <= CONFIG.max_branch_length
        and _SAFE_BRANCH.match(name)
    )
    return name if ok and not _COMMIT_ID.match(name) else None


def _option(args: list[str], *names: str) -> str | None:
    for index, arg in enumerate(args[:-1]):
        if arg in names:
            return args[index + 1]
    return None


def _positionals(args: list[str], with_value: list[str]) -> list[str]:
    found, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in with_value:
            skip = True
        elif not arg.startswith("-"):
            found.append(arg)
    return found


def _git_branch(args: list[str]) -> str | None:
    """The branch a `git switch`, `git checkout` or `git push` leaves the session working on."""
    if not args:
        return None
    command, rest = args[0], args[1:]
    if command in ("switch", "checkout"):
        created = _option(rest, "-c", "-C", "--create", "-b", "-B")
        if created:
            return _branch(created)
        tracked = _option(rest, "-t", "--track")
        if tracked:
            return _branch(tracked.split("/", 1)[-1])
        if "--detach" in rest or "--" in rest:
            return None
        names = _positionals(rest, [])
        # `git checkout x` can also restore a file; a name with a dot is taken to be one.
        return _branch(names[0]) if len(names) == 1 and "." not in names[0] else None
    # A push moves the session only when it sets the upstream, which is how a new branch is first
    # pushed. `git push origin main` from another branch, or a delete, says nothing about where it is.
    if command == "push" and ("-u" in rest or "--set-upstream" in rest) and not {"-d", "--delete"} & set(rest):
        names = _positionals(rest, CONFIG.push_options_with_value)
        refspec = names[1] if len(names) >= 2 else ""
        return None if refspec.startswith(":") else _branch(refspec.split(":")[-1])
    return None


def _git_move(words: list[str], folder: str | None) -> BranchMove | None:
    args = words[1:]
    # Global options come before the subcommand: `-C dir` moves the folder, `-c key=value` is skipped.
    while len(args) >= 2 and args[0] in ("-C", "-c"):
        if args[0] == "-C" and folder is not None:
            folder = resolve_folder(folder, args[1])
        args = args[2:]
    branch = _git_branch(args)
    return BranchMove(folder, branch) if branch and folder else None


def _gh_move(words: list[str], folder: str | None) -> BranchMove | None:
    if words[1:3] != ["pr", "create"] or folder is None:
        return None
    head = _option(words, "--head", "-H")
    branch = _branch(head.split(":")[-1]) if head else None
    repo = _option(words, "--repo", "-R")
    return BranchMove(folder, branch, repo if repo and _SAFE_REPO.match(repo) else None) if branch else None


def branch_moves(command: str, cwd: str) -> list[BranchMove]:
    """Every branch a shell command switches to, creates, pushes or opens a PR from, in order.

    Args:
        command: The full command line, Bash or PowerShell.
        cwd: The folder the command started in; a `cd` in the command moves later parts.
    """
    moves = []
    folder: str | None = cwd
    for words in _segments(command):
        program = re.split(r"[\\/]", words[0])[-1].removesuffix(".exe")
        if program in CONFIG.cd_commands and len(words) >= 2:
            folder = resolve_folder(folder, words[-1]) if folder else None
            continue
        reader = {"git": _git_move, "gh": _gh_move}.get(program)
        move = reader(words, folder) if reader else None
        if move:
            moves.append(move)
    return moves
