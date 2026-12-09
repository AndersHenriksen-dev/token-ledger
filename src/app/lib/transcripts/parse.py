"""Turn Claude Code transcripts (`~/.claude/projects/**/*.jsonl`) into API calls, tool calls and sessions.

Only counts, model names, tool names, file paths and program names leave this module. Message
text, tool output and full command lines are read to measure their size and then dropped.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from app.lib.shared.settings import Strict, config_for
from app.lib.transcripts.branches import branch_moves


class ParseConfig(Strict):
    """How tool inputs are reduced to something safe to store."""

    shell_tools: list[str]
    file_path_keys: list[str]
    wrappers: list[str]
    skipped_programs: list[str]
    max_program_length: int
    max_program_digits: int
    image_bytes: int
    worktree_dirs: list[str]


CONFIG = config_for(__name__, ParseConfig)

SYNTHETIC_MODEL = "<synthetic>"
# Leading `NAME=value` assignments, quoted values included, which can hold secrets.
_ENV_ASSIGNMENTS = re.compile(r"""^\s*(?:[A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|\S*)\s+)*""")
_SAFE_PROGRAM = re.compile(r"^[A-Za-z0-9._+-]+$")
_COMMAND_SEPARATORS = re.compile(r"&&|\|\||;|\|")


# The transcript format is Claude Code's, undocumented and changing between versions, so these
# models ignore unknown fields instead of refusing them like `Strict` does: a new field in a new
# Claude Code release must not stop the backfill.
class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


Count = Annotated[int, BeforeValidator(lambda value: value or 0)]


class CacheCreation(_Loose):
    """The cache write split by time to live, present in newer transcripts."""

    ephemeral_5m_input_tokens: Count = 0
    ephemeral_1h_input_tokens: Count = 0


class Usage(_Loose):
    """Token counts for one API response."""

    input_tokens: Count = 0
    output_tokens: Count = 0
    cache_creation_input_tokens: Count = 0
    cache_read_input_tokens: Count = 0
    # Read through `_cache_split`, so an odd value here cannot drop the whole line's usage.
    cache_creation: Any = None
    speed: str | None = None


class ContentBlock(_Loose):
    """One block of a message. Text fields are never declared, so they are never kept."""

    type: str
    id: str | None = None
    name: str | None = None
    # A tool's input is whatever that tool defines; only a few known keys are read from it.
    input: Any = None
    tool_use_id: str | None = None
    # Tool output can be a string or a list of blocks; only its size is measured.
    content: Any = None
    is_error: bool | None = None


class Message(_Loose):
    """The `message` field of a transcript line."""

    id: str | None = None
    model: str | None = None
    # Blocks are validated one by one in `_blocks`, so one odd block cannot drop the line's usage.
    content: Any = None
    usage: Usage | None = None


class Entry(_Loose):
    """One line of a transcript file."""

    type: str
    session_id: str | None = Field(None, alias="sessionId")
    timestamp: datetime | None = None
    cwd: str | None = None
    git_branch: str | None = Field(None, alias="gitBranch")
    is_sidechain: bool = Field(False, alias="isSidechain")
    agent_id: str | None = Field(None, alias="agentId")
    request_id: str | None = Field(None, alias="requestId")
    message: Message | None = None


@dataclass(frozen=True, slots=True)
class ApiCall:
    """One API response, counted once however many transcript lines it was split over."""

    message_id: str
    session_id: str
    request_id: str | None
    timestamp: datetime
    model: str
    is_sidechain: bool
    agent_id: str | None
    speed: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_5m_tokens: int
    cache_write_1h_tokens: int
    git_branch: str | None = None
    cwd: str | None = None


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One tool use and the size of its result. No content, only names, paths and sizes."""

    tool_use_id: str
    session_id: str
    message_id: str
    timestamp: datetime
    tool_name: str
    file_path: str | None
    program: str | None
    input_bytes: int
    result_bytes: int | None = None
    is_error: bool | None = None


@dataclass(frozen=True, slots=True)
class BranchEvent:
    """A shell command that put the session on a branch, for lines whose own `gitBranch` is only `HEAD`."""

    session_id: str
    message_id: str
    timestamp: datetime
    folder: str
    branch: str
    repo: str | None
    seq: int = 0


@dataclass(frozen=True, slots=True)
class Session:
    """Where a session ran, taken from the first transcript line that says."""

    session_id: str
    project: str
    cwd: str | None
    git_branch: str | None


@dataclass(frozen=True, slots=True)
class SkippedLines:
    """Lines that could not be read, by reason, so the backfill can report them."""

    not_json: int = 0
    invalid: int = 0


@dataclass(slots=True)
class Transcripts:
    """Everything read from a folder of transcripts."""

    files: int = 0
    lines: int = 0
    skipped: SkippedLines = field(default_factory=SkippedLines)
    api_calls: list[ApiCall] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    sessions: list[Session] = field(default_factory=list)
    branch_events: list[BranchEvent] = field(default_factory=list)


def _utc(moment: datetime) -> datetime:
    """A naive UTC datetime, which is how DuckDB `TIMESTAMP` columns store time."""
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(UTC).replace(tzinfo=None)


def project_name(cwd: str | None, folder_name: str) -> str:
    """The last folder of the working directory, or the transcript folder's name when there is none.

    A subagent's worktree under `.claude/worktrees/` belongs to the repo that holds it.

    Windows paths are read as Windows paths on any machine, so the tests and a Linux run agree.
    """
    if not cwd:
        return folder_name
    path = PureWindowsPath(cwd) if "\\" in cwd or ":" in cwd[:3] else PurePosixPath(cwd)
    parts, marker = list(path.parts), CONFIG.worktree_dirs
    for index in range(1, len(parts) - len(marker) + 1):
        if parts[index : index + len(marker)] == marker and parts[index - 1] != path.anchor:
            return parts[index - 1]
    return path.name or folder_name


def _strip_wrapper(words: list[str]) -> list[str]:
    """Drop a runner such as `uv run` so `uv run pytest` is recorded as `pytest`."""
    for wrapper in CONFIG.wrappers:
        wrapper_words = wrapper.split()
        if words[: len(wrapper_words)] == wrapper_words and len(words) > len(wrapper_words):
            return words[len(wrapper_words) :]
    return words


def _program_of(segment: str) -> str | None:
    """The program a command segment runs, skipping `VAR=value` prefixes, which can hold secrets."""
    words = [word.strip("\"'") for word in _ENV_ASSIGNMENTS.sub("", segment).split()]
    words = _strip_wrapper([word for word in words if word])
    if not words:
        return None
    return re.split(r"[\\/]", words[0])[-1]


def program_name(command: str) -> str | None:
    """The first real program in a shell command line, such as `pytest` in `cd repo && uv run pytest -x`.

    Anything that does not look like a plain program name is stored as "other", so no argument,
    path fragment or secret can end up in the ledger by accident.
    """
    for segment in _COMMAND_SEPARATORS.split(command):
        program = _program_of(segment)
        if program is None or program in CONFIG.skipped_programs:
            continue
        too_long = len(program) > CONFIG.max_program_length
        # A token with many digits is more likely a key or an id than a program name.
        if too_long or sum(char.isdigit() for char in program) > CONFIG.max_program_digits:
            return "other"
        if not _SAFE_PROGRAM.match(program):
            return "other"
        return program
    return None


def _file_path(tool_input: dict[str, Any]) -> str | None:
    for key in CONFIG.file_path_keys:
        value = tool_input.get(key)
        if isinstance(value, str):
            return value
    return None


def _without_images(value: object) -> tuple[object, int]:
    """The value with every image block, at any depth, replaced by null, and how many there were."""
    if isinstance(value, dict):
        if value.get("type") == "image":
            return None, 1
        pairs = [(key, _without_images(item)) for key, item in value.items()]
        return {key: item for key, (item, _) in pairs}, sum(count for _, (_, count) in pairs)
    if isinstance(value, list):
        items = [_without_images(item) for item in value]
        return [item for item, _ in items], sum(count for _, count in items)
    return value, 0


def _size_in_bytes(value: object) -> int:
    """Size as the model sees it: text and JSON by their UTF-8 bytes, each image as `image_bytes`."""
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    stripped, images = _without_images(value)
    return len(json.dumps(stripped, ensure_ascii=False).encode("utf-8")) + images * CONFIG.image_bytes


def _cache_split(raw: object) -> CacheCreation | None:
    try:
        return CacheCreation.model_validate(raw) if raw is not None else None
    except ValidationError:
        return None


def _api_call(entry: Entry, session_id: str, timestamp: datetime) -> ApiCall | None:
    message = entry.message
    if message is None or message.id is None or message.model in (None, SYNTHETIC_MODEL):
        return None
    usage = message.usage or Usage()
    cache = _cache_split(usage.cache_creation)
    write_1h = cache.ephemeral_1h_input_tokens if cache else 0
    # Older transcripts have no split; their cache writes all used the default 5-minute TTL.
    write_5m = cache.ephemeral_5m_input_tokens if cache else usage.cache_creation_input_tokens
    return ApiCall(
        message_id=message.id,
        session_id=session_id,
        request_id=entry.request_id,
        timestamp=timestamp,
        model=message.model or "",
        is_sidechain=entry.is_sidechain,
        agent_id=entry.agent_id,
        git_branch=entry.git_branch,
        cwd=entry.cwd,
        speed=usage.speed,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens,
        cache_write_5m_tokens=write_5m,
        cache_write_1h_tokens=write_1h,
    )


def _merge(first: ApiCall, later: ApiCall) -> ApiCall:
    """Combine two lines of the same response.

    Claude Code writes one line per content block, and the counts on early lines can be partial,
    so the largest value of each count is the true one.
    """
    return replace(
        first,
        speed=first.speed or later.speed,
        input_tokens=max(first.input_tokens, later.input_tokens),
        output_tokens=max(first.output_tokens, later.output_tokens),
        cache_read_tokens=max(first.cache_read_tokens, later.cache_read_tokens),
        cache_write_5m_tokens=max(first.cache_write_5m_tokens, later.cache_write_5m_tokens),
        cache_write_1h_tokens=max(first.cache_write_1h_tokens, later.cache_write_1h_tokens),
    )


def _blocks(entry: Entry) -> Iterator[ContentBlock]:
    if entry.message is None or not isinstance(entry.message.content, list):
        return
    for raw in entry.message.content:
        try:
            yield ContentBlock.model_validate(raw)
        except ValidationError:
            continue


def _tool_uses(entry: Entry, session_id: str, timestamp: datetime) -> Iterator[ToolCall]:
    message_id = entry.message.id if entry.message else None
    for block in _blocks(entry):
        if block.type != "tool_use" or block.id is None or block.name is None or message_id is None:
            continue
        tool_input = block.input if isinstance(block.input, dict) else {}
        command = tool_input.get("command")
        is_shell = block.name in CONFIG.shell_tools and isinstance(command, str)
        yield ToolCall(
            tool_use_id=block.id,
            session_id=session_id,
            message_id=message_id,
            timestamp=timestamp,
            tool_name=block.name,
            file_path=_file_path(tool_input),
            program=program_name(command) if is_shell and isinstance(command, str) else None,
            input_bytes=_size_in_bytes(tool_input),
        )


def _branch_events(entry: Entry, session_id: str, timestamp: datetime) -> Iterator[tuple[str, BranchEvent]]:
    """Branch moves in this line's shell commands, keyed by tool use id so a copied line counts once."""
    message_id = entry.message.id if entry.message else None
    if message_id is None or not entry.cwd:
        return
    for block in _blocks(entry):
        command = block.input.get("command") if isinstance(block.input, dict) else None
        if block.type != "tool_use" or block.id is None or block.name not in CONFIG.shell_tools:
            continue
        if not isinstance(command, str):
            continue
        for index, move in enumerate(branch_moves(command, entry.cwd)):
            event = BranchEvent(session_id, message_id, timestamp, move.folder, move.branch, move.repo)
            yield f"{block.id}/{index}", event


def _tool_results(entry: Entry) -> Iterator[tuple[str, int, bool]]:
    for block in _blocks(entry):
        if block.type == "tool_result" and block.tool_use_id is not None:
            yield block.tool_use_id, _size_in_bytes(block.content), bool(block.is_error)


def _read_lines(path: Path, transcripts: Transcripts) -> Iterator[Entry]:
    not_json = invalid = 0
    with path.open(encoding="utf-8-sig", errors="replace") as file:
        for line in file:
            if not line.strip():
                continue
            transcripts.lines += 1
            try:
                yield Entry.model_validate(json.loads(line))
            except json.JSONDecodeError:
                not_json += 1
            except ValidationError:
                invalid += 1
    skipped = transcripts.skipped
    transcripts.skipped = SkippedLines(skipped.not_json + not_json, skipped.invalid + invalid)


def transcript_files(source: Path) -> list[Path]:
    """Every transcript under the source folder, subagent transcripts included, in a stable order."""
    return sorted(source.rglob("*.jsonl"))


def read_transcripts(files: Iterable[Path], source: Path) -> Transcripts:
    """Read transcript files into API calls, tool calls and sessions.

    An API response is identified by its message id across all files, because a resumed or
    forked session copies earlier lines into a new file, and counting them twice would double
    the cost. The first file that holds a response owns it.

    Args:
        files: The transcript files, usually from `transcript_files`.
        source: The folder they were found in; the first folder below it names the project when a
            transcript has no working directory.

    Returns:
        Everything read, plus counts of the lines that could not be used.
    """
    transcripts = Transcripts()
    calls: dict[str, ApiCall] = {}
    tools: dict[str, ToolCall] = {}
    results: dict[str, tuple[int, bool]] = {}
    sessions: dict[str, Session] = {}
    events: dict[str, BranchEvent] = {}
    for path in files:
        transcripts.files += 1
        folder_name = path.relative_to(source).parts[0] if path.parent != source else source.name
        for entry in _read_lines(path, transcripts):
            if entry.session_id is None or entry.timestamp is None:
                continue
            session_id, timestamp = entry.session_id, _utc(entry.timestamp)
            if session_id not in sessions or (sessions[session_id].cwd is None and entry.cwd):
                sessions[session_id] = Session(
                    session_id, project_name(entry.cwd, folder_name), entry.cwd, entry.git_branch
                )
            if entry.type == "assistant" and (call := _api_call(entry, session_id, timestamp)):
                known = calls.get(call.message_id)
                calls[call.message_id] = _merge(known, call) if known else call
                for tool in _tool_uses(entry, session_id, timestamp):
                    tools.setdefault(tool.tool_use_id, tool)
                for key, event in _branch_events(entry, session_id, timestamp):
                    events.setdefault(key, event)
            elif entry.type == "user":
                for tool_use_id, size, is_error in _tool_results(entry):
                    results.setdefault(tool_use_id, (size, is_error))
    transcripts.api_calls = list(calls.values())
    transcripts.tool_calls = [
        replace(tool, result_bytes=results[tool.tool_use_id][0], is_error=results[tool.tool_use_id][1])
        if tool.tool_use_id in results
        else tool
        for tool in tools.values()
    ]
    transcripts.sessions = list(sessions.values())
    # Moves in one message share its timestamp; `seq` keeps their order for "the last move".
    transcripts.branch_events = [replace(event, seq=seq) for seq, event in enumerate(events.values())]
    return transcripts
