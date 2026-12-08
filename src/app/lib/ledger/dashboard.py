"""Copy the ledger tables the Grafana dashboard reads into Parquet files.

Grafana's DuckDB plugin would otherwise keep the ledger file open, and DuckDB lets only one process
write a file, so `ledger backfill` and `ledger load-otel` would fail while Grafana runs. Parquet
files are read per query and replaced whole, so the two never block each other.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

from app.lib.shared.settings import Strict, config_for


class DashboardConfig(Strict):
    """Where the files go, and which columns each table leaves out."""

    dir_name: str
    tables: dict[str, list[str]]


CONFIG = config_for(__name__, DashboardConfig)


def _existing_tables(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {name for (name,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}


def _select(table: str, excluded: list[str]) -> str:
    # Names come from the config file, never from input data.
    exclude = f" EXCLUDE ({', '.join(excluded)})" if excluded else ""
    return f"SELECT *{exclude} FROM {table}"


def export_dashboard_data(con: duckdb.DuckDBPyConnection, out_dir: Path) -> list[str]:
    """Write one Parquet file per configured table that exists, and return the tables written.

    Each file is written beside its target and then renamed over it, so Grafana never reads half a file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    present = _existing_tables(con)
    for table, excluded in CONFIG.tables.items():
        if table not in present:
            continue
        target = out_dir / f"{table}.parquet"
        partial = target.with_suffix(".parquet.tmp")
        con.execute(f"COPY ({_select(table, excluded)}) TO '{partial.as_posix()}' (FORMAT parquet)")
        os.replace(partial, target)
        written.append(table)
    return written
