"""Write a whole DuckDB table in one go, the way every loader here rebuilds its tables."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import duckdb


def replace_table(con: duckdb.DuckDBPyConnection, name: str, schema: str, rows: Sequence[tuple[Any, ...]]) -> None:
    """Recreate a table and fill it in one statement.

    Rows go in as one list per column and come back out through `unnest`, which DuckDB runs as a
    single vectorised insert; `executemany` would take minutes on a year of transcripts.
    """
    con.execute(f"CREATE OR REPLACE TABLE {name} ({schema})")
    if not rows:
        return
    columns = list(zip(*rows, strict=True))
    unnests = ", ".join(f"unnest(${index + 1})" for index in range(len(columns)))
    con.execute(f"INSERT INTO {name} SELECT {unnests}", [list(column) for column in columns])
