# DuckDB as the ledger

## Why it matters

Every command reads or rebuilds one file, `data/processed/ledger.duckdb`. Knowing how DuckDB stores data, how the
loaders write to it, and what it does not allow explains three design choices that look odd at first: every table is
rebuilt from scratch, rows are inserted as columns, and Grafana reads Parquet copies instead of the database.

## The ideas

### An analytical database in a file

DuckDB is to analytics what SQLite is to apps: a database that runs inside my process and keeps everything in one file.
No server, no password, no port. The difference is the storage layout:

| | Row store (SQLite, Postgres) | Column store (DuckDB) |
|---|---|---|
| Stores | Each row together | Each column together |
| Fast at | Reading or changing one row | Scanning millions of rows for a few columns |
| Typical query | `WHERE id = 42` | `SELECT model, sum(cost_usd) GROUP BY model` |

The ledger's queries are all of the second kind, and a year of my sessions is a few million rows at most. DuckDB
answers them in milliseconds. A time-series database or Postgres server would add a service to run for no gain.

### Rebuild, do not update

Every loader does `CREATE OR REPLACE TABLE`, then inserts everything it read. No `UPDATE`, no "last loaded at"
bookmark. This is the simplest way to be idempotent: the output depends only on the input files and the code. It is
fast enough because one person's history is small, and it means a parser fix reaches all history on the next run.

Each loader wraps its tables in one transaction (`BEGIN`, then `COMMIT` or `ROLLBACK`), so a crash halfway leaves the
old tables, never a mix.

### Inserting as columns

`executemany` with one `INSERT` per row is slow in DuckDB, which is built for bulk work. `replace_table` in
[`shared/tables.py`](../../src/app/lib/shared/tables.py) turns the rows into one Python list per column, passes each as
a parameter, and runs a single statement:

```sql
INSERT INTO transcript_messages SELECT unnest($1), unnest($2), unnest($3), ...
```

DuckDB receives each column whole and inserts them in one vectorised pass.

### JSON columns and typed columns

The OTel tables keep every attribute as a `JSON` column and pull typed columns out in SQL:

```sql
attributes->>'session.id'                          AS session_id,
TRY_CAST(attributes->>'cost_usd' AS DOUBLE)       AS cost_usd
```

`->>` reads a key as text. `TRY_CAST` returns `NULL` when a value does not parse, instead of failing the load. A new
attribute in a future Claude Code version is already stored; using it is a one-line change to the SQL.

### One writer at a time

A DuckDB file can be opened by one process for writing, or by many processes read-only, but not both at once. If
Grafana kept `ledger.duckdb` open, `ledger backfill` would fail with a lock error. That is why
[`dashboard.py`](../../src/app/lib/ledger/dashboard.py) copies the dashboard tables to Parquet files after every load,
and Grafana's DuckDB plugin runs in memory and reads those files. The loaders and Grafana never touch the same file.

Each Parquet file is written as `name.parquet.tmp`, then renamed over the old one. A rename is atomic, so Grafana
reads either the old file or the new one, never half a file. On Windows a file that is open cannot be replaced, so the
rename is retried 5 times, 0.5 seconds apart.

### Naive UTC everywhere

DuckDB `TIMESTAMP` has no time zone. Every timestamp in the ledger is converted to UTC and stored without a zone
(`_utc` in `parse.py`, `_from_nanos` in `otlp.py`). Grafana shows them in the browser's time zone.

## How it is built here

| Table | Written by | Grain |
|---|---|---|
| `prices` | `ledger/store.py` | One row per model id prefix |
| `transcript_messages` | `ledger/store.py` | One row per API call |
| `transcript_tool_calls` | `ledger/store.py` | One row per tool use |
| `sessions` | `ledger/store.py`, in SQL | One row per session |
| `otel_metrics` | `telemetry/store.py` | One row per metric data point |
| `otel_events` | `telemetry/store.py` | One row per event |
| `otel_spans` | `telemetry/store.py` | One row per span |

The two loaders own separate tables. `backfill` never touches `otel_*`, and `load-otel` never touches the transcript
tables, so they can run in any order.

## Try it

```bash
uv run python -c "import duckdb; duckdb.connect('/tmp/demo.duckdb').sql('DESCRIBE otel_events').show()"
```

Or open it read-only in Python, so you never hold the write lock:

```python
import duckdb
con = duckdb.connect("/tmp/demo.duckdb", read_only=True)
con.sql("SELECT event_name, count(*) FROM otel_events GROUP BY 1").show()
con.sql("SELECT attributes FROM otel_events LIMIT 1").show()   # the raw JSON
con.sql("SELECT * FROM read_parquet('/tmp/dashboard/sessions.parquet')").show()  # what Grafana sees
```

The Parquet folder sits beside the database file, so for `/tmp/demo.duckdb` it is `/tmp/dashboard/`.

## Gotchas

- **"Could not set lock on file".** Another process holds the ledger open for writing, usually a Python shell I left
  open. Close it, or open with `read_only=True`.
- **Sums come back as `HUGEINT` (128-bit).** DuckDB widens `sum` of `BIGINT`. Cast with `::BIGINT` where a tool expects 64 bits;
  the dashboard queries do.
- **Never `executemany` a big table.** Use `replace_table`.

## Check yourself

1. Why does the ledger not use Postgres?
   <details><summary>Answer</summary>The queries are scans and aggregates over a few million rows, which a column
   store in a file does in milliseconds, with no server to run.</details>
2. What happens if `backfill` crashes while writing `transcript_tool_calls`?
   <details><summary>Answer</summary>The transaction rolls back and the previous tables stay as they were.</details>
3. Why does Grafana read Parquet instead of `ledger.duckdb`?
   <details><summary>Answer</summary>DuckDB allows one writer per file. A plugin holding the ledger open would block
   every load.</details>

## Read more

- [DuckDB concurrency](https://duckdb.org/docs/stable/connect/concurrency).
- [DuckDB JSON functions](https://duckdb.org/docs/stable/data/json/overview).
- [`tests/ledger/test_store.py`](../../tests/ledger/test_store.py) and
  [`tests/ledger/test_dashboard.py`](../../tests/ledger/test_dashboard.py).
