"""The `ledger` command: `ledger backfill` builds the ledger, `ledger report` reads it."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.lib.ledger.report import cost_per_project, format_report, parse_window
from app.lib.ledger.store import write_ledger
from app.lib.shared.paths import processed_dir
from app.lib.shared.settings import Strict, config_for
from app.lib.transcripts.parse import Transcripts, read_transcripts, transcript_files


class CliConfig(Strict):
    """Where the backfill reads from and writes to, and the report's default window."""

    source_dir: str
    db_name: str
    default_window: str


CONFIG = config_for(__name__, CliConfig)


def _summary(transcripts: Transcripts, unpriced_models: Counter[str]) -> str:
    skipped = transcripts.skipped
    lines = [
        f"Read {transcripts.files} files, {transcripts.lines} lines "
        f"({skipped.not_json} not JSON, {skipped.invalid} not a transcript line).",
        f"Wrote {len(transcripts.api_calls)} API calls, {len(transcripts.tool_calls)} tool calls, "
        f"{len(transcripts.sessions)} sessions.",
    ]
    lines += [f"No price for {model}: {count} calls left out of cost." for model, count in unpriced_models.items()]
    return "\n".join(lines)


def backfill(source: Path, db: Path) -> str:
    """Rebuild the ledger from every transcript under `source` and say what was read."""
    if not source.is_dir():
        raise SystemExit(f"No transcript folder at {source}")
    transcripts = read_transcripts(transcript_files(source), source)
    db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db)) as con:
        write_ledger(con, transcripts)
        unpriced = Counter(
            dict(
                con.execute(
                    "SELECT model, count(*) FROM transcript_messages WHERE cost_usd IS NULL GROUP BY model"
                ).fetchall()
            )
        )
    return _summary(transcripts, unpriced)


def report(db: Path, window: str, now: datetime) -> str:
    """Cost per project over the window ending at `now` (naive UTC)."""
    if not db.is_file():
        raise SystemExit(f"No ledger at {db}. Run `ledger backfill` first.")
    since = now - parse_window(window)
    with duckdb.connect(str(db), read_only=True) as con:
        return format_report(cost_per_project(con, since), since)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger", description=__doc__)
    parser.add_argument("--db", type=Path, default=processed_dir() / CONFIG.db_name, help="the DuckDB file")
    commands = parser.add_subparsers(dest="command", required=True)
    fill = commands.add_parser("backfill", help="rebuild the ledger from Claude Code transcripts")
    fill.add_argument("--source", type=Path, default=Path(CONFIG.source_dir).expanduser(), help="transcript folder")
    show = commands.add_parser("report", help="cost per project")
    show.add_argument("--last", default=CONFIG.default_window, help="window such as 30d")
    return parser


def main(argv: list[str] | None = None) -> None:
    """Entry point for `uv run ledger`."""
    args = _parser().parse_args(argv)
    if args.command == "backfill":
        print(backfill(args.source, args.db))
    else:
        try:
            print(report(args.db, args.last, datetime.now(UTC).replace(tzinfo=None)))
        except ValueError as error:
            raise SystemExit(str(error)) from error
