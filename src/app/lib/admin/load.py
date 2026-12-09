"""The two `ledger` commands of the company view: `load-admin` reads the API, `reconcile` compares it with mine."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from app.lib.admin.client import CONFIG, AdminApiError, Source, connect, read_company
from app.lib.admin.reconcile import format_reconciliation, reconcile
from app.lib.admin.store import write_company


def default_range(today: date) -> tuple[date, date]:
    """The last `default_days` whole days, ending with today (the API counts today as partial)."""
    until = today + timedelta(days=1)
    return until - timedelta(days=CONFIG.default_days), until


def load_admin(source: Source, since: date, until: date, db: Path, now: datetime) -> str:
    """Rebuild the admin and company tables from the API over [since, until), reconcile, and say what was read."""
    if until <= since:
        raise SystemExit("--until must be after --since")
    try:
        data = read_company(connect(source), since, until)
    except AdminApiError as error:
        raise SystemExit(str(error)) from error
    except OSError as error:
        hint = " Start it with `uv run mock-admin-api`." if source == "mock" else ""
        raise SystemExit(f"Cannot reach the {source} Admin API: {error}.{hint}") from error
    db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db)) as con:
        write_company(con, data, now.astimezone(UTC).replace(tzinfo=None))
        totals = reconcile(con)
        (cost,) = con.execute("SELECT coalesce(sum(cost_usd), 0) FROM company_daily").fetchone() or (0.0,)
    refreshed = data.refreshed_at.strftime("%Y-%m-%d %H:%M UTC") if data.refreshed_at else "unknown"
    summary = (
        f"Read {data.organization.name} ({source}): {len(data.workspaces)} workspaces, {len(data.usage)} usage rows, "
        f"{len(data.cost)} cost rows, {since} to {until} (exclusive), ${cost:,.2f}. Data complete to {refreshed}."
    )
    return summary + "\n" + format_reconciliation(totals)


def reconcile_ledger(db: Path) -> str:
    """Rebuild the reconciliation from the tables already in the ledger, after a new backfill or `load-otel`."""
    if not db.is_file():
        raise SystemExit(f"No ledger at {db}. Run `ledger load-admin` first.")
    with duckdb.connect(str(db)) as con:
        return format_reconciliation(reconcile(con))
