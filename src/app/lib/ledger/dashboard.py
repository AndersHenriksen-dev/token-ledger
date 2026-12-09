"""Copy the ledger tables the Grafana dashboard reads into Parquet files.

Grafana's DuckDB plugin would otherwise keep the ledger file open, and DuckDB lets only one process
write a file, so `ledger backfill` and `ledger load-otel` would fail while Grafana runs. Parquet
files are read per query and replaced whole, so the two never block each other.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import duckdb

from app.lib.shared.settings import Strict, config_for


class DashboardConfig(Strict):
    """Where the files go, and which columns each table leaves out."""

    dir_name: str
    tables: dict[str, list[str]]
    replace_attempts: int
    replace_wait_seconds: float


CONFIG = config_for(__name__, DashboardConfig)


def _existing_columns(con: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    """Every table in the ledger and its columns."""
    columns: dict[str, set[str]] = {}
    rows = con.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'main'"
    ).fetchall()
    for table, column in rows:
        # Lower case, because EXCLUDE matches names without regard to case.
        columns.setdefault(table, set()).add(column.lower())
    return columns


def _select(table: str, excluded: list[str]) -> str:
    # Names come from the config file, never from input data.
    exclude = f" EXCLUDE ({', '.join(excluded)})" if excluded else ""
    return f"SELECT *{exclude} FROM {table}"


def _replace(partial: Path, target: Path) -> None:
    """Swap the new file in. Windows refuses while Grafana is reading the old one, so try a few times."""
    for attempt in range(CONFIG.replace_attempts):
        try:
            os.replace(partial, target)
            return
        except PermissionError:
            if attempt == CONFIG.replace_attempts - 1:
                partial.unlink(missing_ok=True)
                raise
            time.sleep(CONFIG.replace_wait_seconds)


def export_dashboard_data(con: duckdb.DuckDBPyConnection, out_dir: Path) -> list[str]:
    """Write one Parquet file per configured table that exists, and return the tables written.

    Each file is written beside its target and then renamed over it, so Grafana never reads half a file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    present = _existing_columns(con)
    for table, configured in CONFIG.tables.items():
        if table not in present:
            continue
        # A table written by an older version can lack a column that is excluded now, for example
        # `transcript_messages.cwd` before the next backfill. EXCLUDE refuses a missing column.
        excluded = [column for column in configured if column.lower() in present[table]]
        target = out_dir / f"{table}.parquet"
        partial = target.with_suffix(".parquet.tmp")
        quoted = partial.as_posix().replace("'", "''")
        con.execute(f"COPY ({_select(table, excluded)}) TO '{quoted}' (FORMAT parquet)")
        _replace(partial, target)
        written.append(table)
    return written
