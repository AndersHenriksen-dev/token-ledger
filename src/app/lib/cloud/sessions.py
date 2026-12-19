"""Read the totals of claude.ai cloud sessions and write them to the ledger as `cloud_sessions`.

Cloud sessions leave no transcript on this PC, and a copy pulled down with `claude --teleport` holds only part of the
history. Every cloud session keeps its own token and cost totals, though, and those are what this module loads. One
record per session is collected from a cloud thread (see docs/setup/cloud-sessions.md) into `data/raw/cloud/`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from app.lib.shared.settings import Strict, config_for
from app.lib.shared.tables import replace_table


class SessionsConfig(Strict):
    """Where the records are and how a session's project is named."""

    dir_name: str
    file_glob: str
    coordinator_title: str
    fallback_project: str
    excluded_kinds: list[str]


CONFIG = config_for(__name__, SessionsConfig)
_COORDINATOR = re.compile(CONFIG.coordinator_title)


class _Record(BaseModel):
    # Collected from the sessions API, which adds fields over time, so unknown ones are ignored.
    model_config = ConfigDict(extra="ignore")


class Usage(_Record):
    """A session's totals over its whole life, priced by Claude Code at API list price."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float


class SessionRecord(_Record):
    """One line of `data/raw/cloud/*.jsonl`."""

    id: str
    title: str = ""
    created_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    origin: str = ""
    environment_kind: str
    parent_session_id: str | None = None
    repos: list[str] = []
    usage: Usage | None = None


@dataclass(frozen=True, slots=True)
class CloudSessions:
    """Every record read, the latest per session, with counts of what was left out."""

    records: dict[str, SessionRecord]
    bad_lines: int


SCHEMA = """
    session_id VARCHAR, project VARCHAR, title VARCHAR, parent_session_id VARCHAR, origin VARCHAR,
    created_at TIMESTAMP, updated_at TIMESTAMP, repos VARCHAR, input_tokens BIGINT, output_tokens BIGINT,
    cache_read_tokens BIGINT, cache_write_tokens BIGINT, tokens BIGINT, cost_usd DOUBLE
"""


def read_records(folder: Path) -> CloudSessions:
    """Read every record file. A later line for the same session replaces an earlier one."""
    records: dict[str, SessionRecord] = {}
    bad = 0
    for path in sorted(folder.glob(CONFIG.file_glob)):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = SessionRecord.model_validate_json(line)
            except ValidationError:
                bad += 1
                continue
            records[record.id] = record
    return CloudSessions(records, bad)


def _slug(name: str) -> str:
    """`Token Ledger` becomes `token-ledger`, so a project chat lines up with the local folder of the same repo."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _coordinator_name(record: SessionRecord | None) -> str | None:
    match = _COORDINATOR.match(record.title) if record else None
    return match.group("project") if match else None


def project_of(record: SessionRecord, records: dict[str, SessionRecord]) -> str:
    """The claude.ai project a session belongs to, else its first repository, else the fallback name.

    A project thread can name several repositories, and the first is not always the one it worked on, so the project
    chat it hangs from is the better name.
    """
    parent = records.get(record.parent_session_id or "")
    name = _coordinator_name(record) or _coordinator_name(parent)
    if name:
        return _slug(name)
    if record.repos:
        return record.repos[0].rsplit("/", 1)[-1]
    return CONFIG.fallback_project


def _naive(moment: datetime | None) -> datetime | None:
    # The ledger keeps naive UTC, like the transcript tables.
    return moment.replace(tzinfo=None) if moment else None


def session_rows(sessions: CloudSessions) -> list[tuple[Any, ...]]:
    """One row per cloud session with totals. Local Remote Control sessions are left out: their transcripts count."""
    rows = []
    for record in sessions.records.values():
        usage = record.usage
        if usage is None or record.environment_kind in CONFIG.excluded_kinds:
            continue
        tokens = usage.input_tokens + usage.output_tokens + usage.cache_read_tokens + usage.cache_write_tokens
        rows.append(
            (
                record.id,
                project_of(record, sessions.records),
                record.title,
                record.parent_session_id,
                record.origin,
                _naive(record.created_at),
                _naive(record.updated_at),
                ",".join(record.repos),
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_tokens,
                usage.cache_write_tokens,
                tokens,
                usage.cost_usd,
            )
        )
    return rows


def write_cloud_sessions(con: duckdb.DuckDBPyConnection, sessions: CloudSessions) -> int:
    """Replace the `cloud_sessions` table and return how many rows it has."""
    rows = session_rows(sessions)
    replace_table(con, "cloud_sessions", SCHEMA, rows)
    return len(rows)
