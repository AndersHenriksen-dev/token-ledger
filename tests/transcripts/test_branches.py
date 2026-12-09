"""Tests for reading branch moves out of git and gh commands."""

from __future__ import annotations

import pytest

from app.lib.transcripts.branches import BranchMove, branch_moves, resolve_folder

HOME = "/home/me/code"
WIN = "C:\\Users\\me\\code"


class TestBranchMoves:
    @pytest.mark.parametrize(
        ("command", "branch"),
        [
            ("git switch -c feat/x", "feat/x"),
            ("git switch -q -c feat/x", "feat/x"),
            ("git switch feat/x -q", "feat/x"),
            ("git checkout -b fix-1", "fix-1"),
            ("git checkout -q feat/x", "feat/x"),
            ("git push -q -u origin feat/x", "feat/x"),
            ("git push -u --force-with-lease origin HEAD:refs/heads/feat/x", "feat/x"),
            ("git -c core.quotepath=off push --set-upstream origin +feat/x", "feat/x"),
            ("git checkout -t origin/feat/x", "feat/x"),
            ("gh pr create --base main --head feat/x --title 'A b' --body-file b.md", "feat/x"),
            ("gh pr create --head me:feat/x", "feat/x"),
        ],
    )
    def test_reads_the_branch(self, command: str, branch: str) -> None:
        assert [m.branch for m in branch_moves(command, HOME)] == [branch]

    @pytest.mark.parametrize(
        "command",
        [
            "git status --short",
            "git push",
            "git push origin",
            "git push origin HEAD",
            "git push origin main",
            "git push -u origin --delete old",
            "git push -u origin :old",
            "git checkout -b --force",
            "gh pr create --head --title x",
            f"git switch -c {'a' * 101}",
            'git commit -m "fix; git switch -c evil"',
            "git commit -F - <<'EOF'\nbody\ngit switch -c evil\nEOF",
            "cd ~/code && git switch -c a",
            "git checkout -- README.md",
            "git checkout README.md",
            "git checkout 1a2b3c4d",
            "git switch --detach",
            "git commit -C abc123",
            "gh pr view 3 --repo me/a",
            "git switch -c 'bad name; rm -rf'",
            "echo 'unbalanced",
        ],
    )
    def test_ignores_commands_that_name_no_branch(self, command: str) -> None:
        assert branch_moves(command, HOME) == []

    def test_cd_moves_the_folder_for_later_parts(self) -> None:
        moves = branch_moves("cd alpha && git switch -c a; cd ../beta && git push -u origin b", HOME)
        assert moves == [BranchMove(f"{HOME}/alpha", "a"), BranchMove(f"{HOME}/beta", "b")]

    def test_order_within_one_command_is_kept(self) -> None:
        moves = branch_moves("git switch main && git switch -c feat/x", HOME)
        assert [m.branch for m in moves] == ["main", "feat/x"]

    def test_git_dash_c_names_the_folder(self) -> None:
        assert branch_moves("git -C /srv/repo switch -c a", HOME) == [BranchMove("/srv/repo", "a")]

    def test_gh_repo_is_kept(self) -> None:
        moves = branch_moves("gh pr create --repo Me/Alpha --head a --title t", HOME)
        assert moves == [BranchMove(HOME, "a", "Me/Alpha")]

    def test_gh_repo_that_is_not_a_slug_is_dropped(self) -> None:
        assert branch_moves("gh pr create -R 'x y' --head a", HOME) == [BranchMove(HOME, "a")]

    def test_powershell(self) -> None:
        moves = branch_moves('Set-Location "C:\\Users\\me\\code\\alpha"; git switch -c a', WIN)
        assert moves == [BranchMove("C:\\Users\\me\\code\\alpha", "a")]


class TestResolveFolder:
    def test_relative_and_parent(self) -> None:
        assert resolve_folder(HOME, "../other") == "/home/me/other"

    def test_absolute_wins(self) -> None:
        assert resolve_folder(HOME, "/tmp") == "/tmp"

    def test_windows_relative(self) -> None:
        assert resolve_folder(WIN, "alpha") == "C:\\Users\\me\\code\\alpha"

    def test_git_bash_drive(self) -> None:
        assert resolve_folder(WIN, "/c/Users/me/x") == "C:\\Users\\me\\x"
