"""Tests for linking transcript messages to PRs and the cost per PR views."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from app.lib.ledger.store import write_ledger
from app.lib.prs.fetch import RepoFolder, pulls_of, repo_folders
from app.lib.prs.store import write_prs
from app.lib.transcripts.parse import read_transcripts, transcript_files


@pytest.fixture
def con(ledger: duckdb.DuckDBPyConnection, clone: Path, gh: None) -> duckdb.DuckDBPyConnection:
    cwds = [cwd for (cwd,) in ledger.execute("SELECT cwd FROM sessions").fetchall()]
    write_prs(ledger, repo_folders(cwds), pulls_of("me/alpha"))
    return ledger


def costs(con: duckdb.DuckDBPyConnection) -> dict[int, tuple[object, ...]]:
    rows = con.execute(
        "SELECT number, sessions, api_calls, output_tokens, cost_usd, merged, merged_and_passed FROM pr_costs"
    ).fetchall()
    return {row[0]: row[1:] for row in rows}


class TestLinking:
    def test_branch_work_before_the_merge_goes_to_the_pr(self, con: duckdb.DuckDBPyConnection) -> None:
        assert costs(con)[1] == (1, 2, 80_000, pytest.approx(2.0), True, True)

    def test_a_reused_branch_goes_to_the_next_pr(self, con: duckdb.DuckDBPyConnection) -> None:
        assert costs(con)[3][:2] == (1, 1)

    def test_a_pr_with_no_local_work_costs_nothing(self, con: duckdb.DuckDBPyConnection) -> None:
        assert costs(con)[2] == (0, 0, 0, 0.0, False, False)

    def test_a_fork_pr_on_main_gets_nothing(self, con: duckdb.DuckDBPyConnection) -> None:
        assert costs(con)[4][:2] == (0, 0)

    def test_main_and_unknown_folders_stay_unlinked(self, con: duckdb.DuckDBPyConnection) -> None:
        linked = {m for (m,) in con.execute("SELECT message_id FROM pr_messages").fetchall()}
        assert linked == {"msg_s1_11", "msg_s1_12", "msg_s2_14", "msg_s4_16", "msg_s4_17", "msg_s4_18"}

    def test_head_session_takes_the_branch_from_its_commands(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(
            "SELECT number, sessions, api_calls, inferred_calls FROM pr_costs WHERE number = 5"
        ).fetchall()
        assert rows == [(5, 1, 3, 3)]

    def test_switching_back_to_main_ends_the_link(self, con: duckdb.DuckDBPyConnection) -> None:
        row = con.execute("SELECT repo, branch FROM message_branches WHERE message_id = 'msg_s4_19'").fetchone()
        assert row == ("me/alpha", "main")

    def test_cost_by_model(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute("SELECT number, model, api_calls FROM pr_model_costs ORDER BY number").fetchall()
        assert rows == [(1, "claude-opus-4-5", 2), (3, "claude-opus-4-5", 1), (5, "claude-opus-4-5", 3)]


class TestRebuilds:
    def test_running_twice_gives_the_same_result(self, con: duckdb.DuckDBPyConnection) -> None:
        before = costs(con)
        cwds = [cwd for (cwd,) in con.execute("SELECT cwd FROM sessions").fetchall()]
        write_prs(con, repo_folders(cwds), pulls_of("me/alpha"))
        assert costs(con) == before

    def test_one_folder_spelled_two_ways_counts_once(self, con: duckdb.DuckDBPyConnection, clone: Path) -> None:
        before = costs(con)
        folders = [RepoFolder(str(clone), "me/alpha"), RepoFolder(str(clone).upper() + "/", "me/alpha")]
        write_prs(con, folders, pulls_of("me/alpha"))
        assert costs(con) == before

    def test_views_survive_a_new_backfill(self, con: duckdb.DuckDBPyConnection, transcripts: Path) -> None:
        before = costs(con)
        write_ledger(con, read_transcripts(transcript_files(transcripts), transcripts))
        assert costs(con) == before
