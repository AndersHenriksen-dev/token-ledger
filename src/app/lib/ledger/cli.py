"""The `ledger` command.

`backfill`, `load-cloud`, `pull-cloud`, `load-otel`, `load-admin` and `load-prs` build the ledger; `report`, `prs`,
`waste`, `weekly`, `alerts` and `reconcile` read it; `telemetry-env` sets telemetry up.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from app.lib.admin.load import default_range, load_admin, reconcile_ledger
from app.lib.cloud.sessions import CONFIG as CLOUD
from app.lib.cloud.sessions import read_records, write_cloud_sessions
from app.lib.ledger.budget import breaches_now, format_status, load_budget, notify_new
from app.lib.ledger.dashboard import CONFIG as DASHBOARD
from app.lib.ledger.dashboard import export_dashboard_data
from app.lib.ledger.periods import local_today, monday_of, parse_week, week_label
from app.lib.ledger.report import cloud_cost_per_project, cost_per_project, format_report, merge_costs, parse_window
from app.lib.ledger.store import write_ledger
from app.lib.ledger.weekly import CONFIG as WEEKLY
from app.lib.ledger.weekly import weekly_report
from app.lib.prs.fetch import GitHubError, PullRequest, my_owners, pulls_of, repo_folders
from app.lib.prs.report import format_pr_report, pr_report
from app.lib.prs.store import write_prs
from app.lib.shared.paths import outputs_dir, processed_dir, raw_dir
from app.lib.shared.settings import Strict, config_for
from app.lib.telemetry.cloud import pull_cloud
from app.lib.telemetry.env import cloud_snippet, settings_snippet
from app.lib.telemetry.otlp import Telemetry, read_telemetry
from app.lib.telemetry.store import write_telemetry
from app.lib.transcripts.parse import Transcripts, read_transcripts, transcript_files
from app.lib.waste.rules import find_waste, write_waste


class CliConfig(Strict):
    """Where the backfill reads from and writes to, and the report's default window."""

    source_dir: str
    db_name: str
    otel_dir: str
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


def _export(con: duckdb.DuckDBPyConnection, db: Path) -> str:
    """Refresh the dashboard's files. The ledger is already written, so a failure here only warns."""
    try:
        export_dashboard_data(con, db.parent / DASHBOARD.dir_name)
    except (OSError, duckdb.IOException) as error:
        return f"\nDashboard files not refreshed ({error}). Rerun once Grafana is idle."
    return ""


def _export_db(db: Path) -> str:
    with duckdb.connect(str(db)) as con:
        return _export(con, db)


def backfill(source: Path, db: Path) -> str:
    """Rebuild the ledger from every transcript under `source` and say what was read."""
    if not source.is_dir():
        raise SystemExit(f"No transcript folder at {source}")
    transcripts = read_transcripts(transcript_files(source), source)
    db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db)) as con:
        write_ledger(con, transcripts)
        hits = write_waste(con)
        unpriced = Counter(
            dict(
                con.execute(
                    "SELECT model, count(*) FROM transcript_messages WHERE cost_usd IS NULL GROUP BY model"
                ).fetchall()
            )
        )
        warning = _export(con, db)
    return _summary(transcripts, unpriced) + f"\nFound {len(hits)} waste hits." + warning


def _otel_summary(telemetry: Telemetry, con: duckdb.DuckDBPyConnection) -> str:
    lines = [
        f"Read {telemetry.files} files, {telemetry.lines} exports ({telemetry.bad_lines} unreadable).",
        f"Wrote {len(telemetry.metric_points)} metric points, {len(telemetry.events)} events, "
        f"{len(telemetry.spans)} spans.",
    ]
    if telemetry.redacted_attributes or telemetry.dropped_events:
        lines.append(
            f"Dropped {telemetry.redacted_attributes} content attributes and {telemetry.dropped_events} content "
            "events that the Collector should have removed. Check collector/otel-collector.yaml."
        )
    (cumulative,) = con.execute("SELECT count(*) FROM otel_metrics WHERE temporality = 'cumulative'").fetchone() or (0,)
    if cumulative:
        lines.append(f"{cumulative} metric points are cumulative, so summing them overcounts. Set delta temporality.")
    return "\n".join(lines)


def load_otel(source: Path, db: Path) -> str:
    """Rebuild the `otel_*` tables from the Collector's files under `source` and say what was read."""
    if not source.is_dir():
        raise SystemExit(f"No telemetry folder at {source}. Start the Collector with `docker compose up -d`.")
    telemetry = read_telemetry(source)
    db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db)) as con:
        write_telemetry(con, telemetry)
        return _otel_summary(telemetry, con) + _export(con, db)


def _open(db: Path) -> duckdb.DuckDBPyConnection:
    if not db.is_file():
        raise SystemExit(f"No ledger at {db}. Run `ledger backfill` first.")
    return duckdb.connect(str(db), read_only=True)


def load_cloud(source: Path, db: Path) -> str:
    """Rebuild `cloud_sessions` from the collected records under `source` and say what was read."""
    sessions = read_records(source)
    db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db)) as con:
        written = write_cloud_sessions(con, sessions)
        summary = f"Read {len(sessions.records)} cloud sessions ({sessions.bad_lines} bad lines), wrote {written}."
        return summary + _export(con, db)


def report(db: Path, window: str, now: datetime) -> str:
    """Cost per project over the window ending at `now` (naive UTC), local transcripts and cloud sessions together."""
    since = now - parse_window(window)
    with _open(db) as con:
        cloud = cloud_cost_per_project(con, since) if _has_table(con, "cloud_sessions") else []
        return format_report(merge_costs(cost_per_project(con, since), cloud), since)


def _has_table(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    found = con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [name]).fetchone()
    return bool(found and found[0])


# Every folder a message or a git command ran in, so a session that moved into a repo finds it.
FOLDERS_SQL = """
SELECT cwd FROM sessions WHERE cwd IS NOT NULL
UNION SELECT cwd FROM transcript_messages WHERE cwd IS NOT NULL
UNION SELECT folder FROM transcript_branch_events
"""
NAMED_REPOS_SQL = "SELECT DISTINCT repo FROM transcript_branch_events WHERE repo IS NOT NULL"


def _unique_repos(repos: list[str]) -> list[str]:
    """One spelling per repo: GitHub names are not case sensitive, so `Me/App` and `me/app` are one."""
    by_key: dict[str, str] = {}
    for repo in sorted(repos):
        by_key.setdefault(repo.lower(), repo)
    return sorted(by_key.values())


def _fetch_prs(repos: list[str]) -> tuple[list[PullRequest], list[str]]:
    """Every repo's PRs, and one error line per repo that failed, so one bad repo does not stop the rest."""
    prs: list[PullRequest] = []
    errors = []
    for repo in repos:
        try:
            prs += pulls_of(repo)
        except GitHubError as error:
            errors.append(f"Skipped {repo}: {error}")
    if repos and len(errors) == len(repos):
        raise SystemExit("\n".join(errors))
    return prs, errors


def load_prs(db: Path) -> str:
    """Read the PRs of every GitHub repo the ledger's sessions ran in, and link sessions to them."""
    if not db.is_file():
        raise SystemExit(f"No ledger at {db}. Run `ledger backfill` first.")
    with duckdb.connect(str(db)) as con:
        if not _has_table(con, "sessions"):
            raise SystemExit("No sessions in the ledger. Run `ledger backfill` first.")
        cwds = [cwd for (cwd,) in con.execute(FOLDERS_SQL).fetchall()]
        folders = repo_folders(cwds)
        named = [repo for (repo,) in con.execute(NAMED_REPOS_SQL).fetchall()]
        found = _unique_repos([f.repo for f in folders] + named)
        try:
            owners = my_owners()
        except GitHubError as error:
            raise SystemExit(str(error)) from error
        repos = [repo for repo in found if repo.split("/")[0].lower() in owners]
        prs, errors = _fetch_prs(repos)
        write_prs(con, folders, prs)
        (linked_prs, linked_sessions) = con.execute(
            "SELECT count(DISTINCT (repo, number)), count(DISTINCT m.session_id) "
            "FROM pr_messages JOIN transcript_messages m USING (message_id)"
        ).fetchone() or (0, 0)
        summary = (
            f"Found {len(found)} GitHub repos in {len(cwds)} folders "
            f"({len(cwds) - len(folders)} gone or not on GitHub); read {len(repos)} that are mine.\n"
            f"Wrote {len(prs)} PRs. {linked_sessions} sessions worked on {linked_prs} of them."
        )
        summary += "".join(f"\n{line}" for line in errors)
        return summary + _export(con, db)


def prs_report(db: Path, window: str, now: datetime) -> str:
    """Cost per PR for PRs opened in the window ending at `now` (naive UTC)."""
    with _open(db) as con:
        if not _has_table(con, "pr_costs"):
            raise SystemExit("No PRs in the ledger. Run `ledger load-prs` first.")
        return format_pr_report(pr_report(con, now - parse_window(window)))


def waste(db: Path, window: str, now: datetime) -> str:
    """Every waste hit in the window ending at `now` (naive UTC), most expensive first."""
    since = now - parse_window(window)
    with _open(db) as con:
        hits = [hit for hit in find_waste(con) if hit.ts >= since]
    lines = [f"{'rule':<20} {'times':>6} {'wasted_usd':>10}  {'session':<36}  detail"]
    lines += [f"{h.rule:<20} {h.occurrences:>6} {h.wasted_usd:>10.2f}  {h.session_id:<36}  {h.detail}" for h in hits]
    lines.append(f"{len(hits)} hits, {sum(h.wasted_usd for h in hits):.2f} USD estimated waste.")
    return "\n".join(lines)


def weekly(db: Path, out_dir: Path, week: str | None, now: datetime) -> str:
    """Write the weekly report for `week` (such as 2026-W49), or the last full week, and say where."""
    monday = parse_week(week) if week else monday_of(local_today(now)) - timedelta(days=7)
    with _open(db) as con:
        text = weekly_report(con, monday, load_budget())
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{week_label(monday)}.md"
    path.write_text(text, encoding="utf-8")
    return f"Wrote {path}"


def alerts(db: Path, state: Path, now: datetime) -> str:
    """Check today and this week against the limits, and notify each limit passed for the first time."""
    config = load_budget()
    with _open(db) as con:
        breaches = breaches_now(con, now, config)
    return format_status(config, breaches, notify_new(breaches, state, config.toast_app_id))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger", description=__doc__)
    parser.add_argument("--db", type=Path, default=processed_dir() / CONFIG.db_name, help="the DuckDB file")
    commands = parser.add_subparsers(dest="command", required=True)
    fill = commands.add_parser("backfill", help="rebuild the ledger from Claude Code transcripts")
    fill.add_argument("--source", type=Path, default=Path(CONFIG.source_dir).expanduser(), help="transcript folder")
    otel = commands.add_parser("load-otel", help="rebuild the otel tables from the Collector's files")
    otel.add_argument("--source", type=Path, default=raw_dir() / CONFIG.otel_dir, help="Collector output folder")
    cloud = commands.add_parser("load-cloud", help="rebuild cloud_sessions from the collected cloud session totals")
    cloud.add_argument("--source", type=Path, default=raw_dir() / CLOUD.dir_name, help="folder of record files")
    commands.add_parser("pull-cloud", help="fetch cloud telemetry and session totals from the receiver")
    env = commands.add_parser("telemetry-env", help="print the settings that send telemetry to the Collector")
    env.add_argument("--traces", action="store_true", help="also turn on the traces beta")
    env.add_argument("--cloud", action="store_true", help="the variables for the claude.ai cloud environment instead")
    admin = commands.add_parser("load-admin", help="rebuild the company tables from the Admin API and reconcile")
    admin.add_argument("--source", choices=["mock", "real"], default="mock", help="the mock (default) or the real org")
    admin.add_argument("--since", type=date.fromisoformat, help="first UTC day, default 180 days back")
    admin.add_argument("--until", type=date.fromisoformat, help="day after the last, default tomorrow")
    commands.add_parser("reconcile", help="compare local Claude Code cost with the Admin API, gap by gap")
    show = commands.add_parser("report", help="cost per project")
    show.add_argument("--last", default=CONFIG.default_window, help="window such as 30d")
    hits = commands.add_parser("waste", help="waste hits, most expensive first")
    hits.add_argument("--last", default=CONFIG.default_window, help="window such as 7d")
    week = commands.add_parser("weekly", help="write the weekly Markdown report to outputs/")
    week.add_argument("--week", help="ISO week such as 2026-W49; default is the last full week")
    commands.add_parser("alerts", help="check the budget limits and notify once per limit passed")
    commands.add_parser("load-prs", help="read PRs and CI results with gh and link sessions to them")
    per_pr = commands.add_parser("prs", help="cost per PR, with merge and CI outcome")
    per_pr.add_argument("--last", default=CONFIG.default_window, help="window of PR creation such as 30d")
    return parser


def _read_command(args: argparse.Namespace, now: datetime) -> str:
    if args.command == "prs":
        return prs_report(args.db, args.last, now)
    if args.command == "waste":
        return waste(args.db, args.last, now)
    if args.command == "weekly":
        return weekly(args.db, outputs_dir() / WEEKLY.dir_name, args.week, now)
    if args.command == "alerts":
        return alerts(args.db, args.db.parent / load_budget().state_file, now)
    return report(args.db, args.last, now)


def main(argv: list[str] | None = None) -> None:
    """Entry point for `uv run ledger`."""
    args = _parser().parse_args(argv)
    if args.command == "backfill":
        print(backfill(args.source, args.db))
    elif args.command == "load-cloud":
        print(load_cloud(args.source, args.db))
    elif args.command == "pull-cloud":
        pulled = pull_cloud(raw_dir() / CONFIG.otel_dir, raw_dir() / CLOUD.dir_name, datetime.now(UTC).date())
        print(
            f"Pulled {pulled.batches} telemetry batches and {pulled.sessions} cloud session records "
            f"into {len(pulled.files)} files. Run load-otel and load-cloud to add them."
        )
    elif args.command == "load-otel":
        print(load_otel(args.source, args.db))
    elif args.command == "load-admin":
        since, until = default_range(datetime.now(UTC).date())
        summary = load_admin(args.source, args.since or since, args.until or until, args.db, datetime.now(UTC))
        print(summary + _export_db(args.db))
    elif args.command == "reconcile":
        print(reconcile_ledger(args.db) + _export_db(args.db))
    elif args.command == "load-prs":
        print(load_prs(args.db))
    elif args.command == "telemetry-env":
        print(cloud_snippet() if args.cloud else settings_snippet(args.traces))
    else:
        try:
            print(_read_command(args, datetime.now(UTC).replace(tzinfo=None)))
        except (ValueError, duckdb.Error) as error:
            raise SystemExit(str(error)) from error
