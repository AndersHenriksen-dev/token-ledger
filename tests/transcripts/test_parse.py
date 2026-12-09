"""Tests for reading transcripts: deduplication, tool calls, and that no text gets through."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from app.lib.transcripts.parse import (
    Transcripts,
    _size_in_bytes,
    program_name,
    project_name,
    read_transcripts,
    transcript_files,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "transcripts"
SESSION_A = "aaaaaaaa-0000-0000-0000-000000000001"
SESSION_C = "cccccccc-0000-0000-0000-000000000003"


@pytest.fixture(scope="module")
def transcripts() -> Transcripts:
    return read_transcripts(transcript_files(FIXTURE), FIXTURE)


class TestProgramName:
    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("pytest -x", "pytest"),
            ("cd repo && uv run pytest -q", "pytest"),
            ("API_KEY=secret npm test", "npm"),
            ("/usr/bin/git status", "git"),
            ("C:\\tools\\git.exe log", "git.exe"),
            ("python -m pytest", "pytest"),
            ("cd somewhere", None),
            ("", None),
            ("'$(curl evil)' x", "other"),
            ('PASS="my secret123" mytool --x', "mytool"),
            ("TOKEN='abc def' ./deploy.sh", "deploy.sh"),
            ("sk-ant-api03-abcdef123 --x", "other"),
            ("python3.12 -V", "python3.12"),
        ],
    )
    def test_keeps_only_the_program(self, command: str, expected: str | None) -> None:
        assert program_name(command) == expected


class TestProjectName:
    def test_reads_a_windows_path_on_any_machine(self) -> None:
        assert project_name("C:\\Users\\someone\\code\\alpha", "folder") == "alpha"

    def test_reads_a_posix_path(self) -> None:
        assert project_name("/home/someone/beta/", "folder") == "beta"

    def test_a_worktree_belongs_to_its_repo(self) -> None:
        assert project_name("C:\\Users\\someone\\code\\alpha\\.claude\\worktrees\\agent-a1", "f") == "alpha"
        assert project_name("/home/someone/beta/.claude/worktrees/agent-b2", "f") == "beta"

    def test_a_worktree_at_the_root_keeps_its_own_name(self) -> None:
        assert project_name("/.claude/worktrees/agent-a1", "f") == "agent-a1"
        assert project_name("C:\\.claude\\worktrees\\agent-a1", "f") == "agent-a1"

    def test_falls_back_to_the_folder_name(self) -> None:
        assert project_name(None, "folder") == "folder"


class TestReadTranscripts:
    def test_counts_files_and_bad_lines(self, transcripts: Transcripts) -> None:
        assert transcripts.files == 4
        assert transcripts.skipped.not_json == 1
        assert transcripts.skipped.invalid == 0

    def test_counts_each_response_once_across_lines_and_files(self, transcripts: Transcripts) -> None:
        ids = sorted(call.message_id for call in transcripts.api_calls)
        assert ids == ["msg_A1", "msg_A2", "msg_A3", "msg_B1", "msg_C1"]

    def test_takes_the_final_counts_of_a_split_response(self, transcripts: Transcripts) -> None:
        call = next(c for c in transcripts.api_calls if c.message_id == "msg_A1")
        assert (call.output_tokens, call.cache_read_tokens, call.cache_write_5m_tokens) == (120, 1000, 200)
        assert call.session_id == SESSION_A

    def test_keeps_the_cache_write_split_and_fast_mode(self, transcripts: Transcripts) -> None:
        calls = {c.message_id: c for c in transcripts.api_calls}
        assert (calls["msg_A2"].cache_write_5m_tokens, calls["msg_A2"].cache_write_1h_tokens) == (0, 1000)
        assert calls["msg_C1"].speed == "fast"

    def test_marks_subagent_calls(self, transcripts: Transcripts) -> None:
        call = next(c for c in transcripts.api_calls if c.message_id == "msg_A3")
        assert call.is_sidechain and call.agent_id == "x1"

    def test_joins_tool_calls_to_their_results(self, transcripts: Transcripts) -> None:
        tools = {t.tool_use_id: t for t in transcripts.tool_calls}
        assert tools["toolu_1"].program == "pytest"
        assert (tools["toolu_1"].result_bytes, tools["toolu_1"].is_error) == (len(b"3 passed"), False)
        assert tools["toolu_2"].file_path == "C:\\Users\\someone\\code\\alpha\\src\\main.py"
        assert tools["toolu_2"].is_error is True

    def test_names_sessions_by_project(self, transcripts: Transcripts) -> None:
        projects = {s.session_id: s.project for s in transcripts.sessions}
        assert projects[SESSION_A] == projects[SESSION_C] == "alpha"
        assert sorted(set(projects.values())) == ["alpha", "beta"]

    def test_one_odd_block_does_not_drop_the_line(self, tmp_path: Path) -> None:
        line = (
            '{"type": "assistant", "sessionId": "s", "timestamp": "2026-12-01T00:00:00Z", "message": {"id": "m",'
            ' "model": "claude-opus-5-5",'
            ' "content": ["odd", {"type": "tool_use", "id": "t", "name": "X", "input": "y"}],'
            ' "usage": {"input_tokens": 7, "output_tokens": null, "cache_creation": "x"}}}'
        )
        (tmp_path / "s.jsonl").write_text("\ufeff" + line + "\n", encoding="utf-8")
        result = read_transcripts(transcript_files(tmp_path), tmp_path)
        assert [(c.input_tokens, c.output_tokens) for c in result.api_calls] == [(7, 0)]
        assert [t.input_bytes for t in result.tool_calls] == [2]

    def test_keeps_no_text_or_secret(self, transcripts: Transcripts) -> None:
        stored = repr([asdict(x) for x in [*transcripts.api_calls, *transcripts.tool_calls, *transcripts.sessions]])
        for secret in ("PRIVATE", "SECRET", "FAKE_VALUE", "run tests", "3 passed", "file missing"):
            assert secret not in stored


class TestImageResults:
    def test_an_image_counts_as_its_token_size_not_its_base64(self, tmp_path: Path) -> None:
        base = {"sessionId": "s", "timestamp": "2026-12-01T10:00:00Z"}
        use = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/r/shot.png"}}
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 80_000}}
        result = {"type": "tool_result", "tool_use_id": "t1", "content": [image, {"type": "text", "text": "ok"}]}
        lines = [
            base | {"type": "assistant", "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [use]}},
            base | {"type": "user", "message": {"content": [result]}},
        ]
        folder = tmp_path / "proj"
        folder.mkdir()
        (folder / "s.jsonl").write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
        (tool,) = read_transcripts(transcript_files(tmp_path), tmp_path).tool_calls
        assert tool.result_bytes == len(json.dumps([None, {"type": "text", "text": "ok"}]).encode()) + 6400


class TestSizeInBytes:
    def test_nested_images_count_once_each(self) -> None:
        image = {"type": "image", "source": {"data": "A" * 100_000}}
        nested = [{"type": "tool_result", "content": [image, image]}]
        stripped = [{"type": "tool_result", "content": [None, None]}]
        assert _size_in_bytes(nested) == len(json.dumps(stripped).encode()) + 2 * 6400

    def test_text_and_json_keep_their_byte_size(self) -> None:
        assert _size_in_bytes("héllo") == 6
        assert _size_in_bytes([]) == 2
        assert _size_in_bytes(None) == 0
