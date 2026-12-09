# Milestone 2: live telemetry and Grafana

## Why it matters

Transcripts tell me what happened, after the fact. Telemetry tells me as it happens, and adds what transcripts lack:
Claude Code's own cost estimate, request latency and time to first token, tool success and duration, API errors, and
(with traces) the timing of each step inside a prompt. Milestone 2 turns that export on, stores all three signals in
the ledger, and puts a first dashboard on top.

Read [OpenTelemetry](03-opentelemetry.md) first; this lesson assumes its vocabulary.

## The ideas

### Turning the export on

Claude Code only exports telemetry when environment variables tell it to (all facts in this section are from the
[monitoring docs](https://code.claude.com/docs/en/monitoring-usage), checked December 2026). They go in the `env` block of my user
settings, `~/.claude/settings.json`. A repo's `.claude/settings.json` cannot turn the exporters on or redirect them,
so a repo I clone can never send my telemetry somewhere else.

`uv run ledger telemetry-env` prints the block:

| Variable | Value | Why |
|---|---|---|
| `CLAUDE_CODE_ENABLE_TELEMETRY` | `1` | The master switch |
| `OTEL_METRICS_EXPORTER`, `OTEL_LOGS_EXPORTER` | `otlp` | Send metrics and events over OTLP |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `grpc` | Port 4317 |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://127.0.0.1:4317` | The local Collector. Not `localhost`, see Gotchas |
| `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE` | `delta` | Points can be summed |
| `OTEL_METRICS_INCLUDE_REPOSITORY`, `..._VERSION` | `true` | Repo and Claude Code version on every record |
| `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA`, `OTEL_TRACES_EXPORTER` | `1`, `otlp` | Only with `--traces`: spans are a beta |

It also lists the flags that must stay unset, because each one puts content into the telemetry:
`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`,
`OTEL_LOG_RAW_API_BODIES`, `ENABLE_BETA_TRACING_DETAILED`.

### Redaction in three layers

Prompts and responses must never be stored. One safeguard could fail (a flag set by accident, a new attribute in a
new Claude Code version), so there are three:

1. **Claude Code** redacts content by default while the `OTEL_LOG_*` flags are unset.
2. **The Collector** deletes content attributes (`prompt`, `response`, `tool_input`, `full_command`, `error`, ...) and
   attributes that identify me (`user.email`, `host.name`, `process.owner`, ...) with the `attributes/redact` and
   `resource/redact` processors, and drops whole content-only events (`api_request_body`, `api_response_body`,
   `system_prompt`) and the `tool.output` span event with `filter/content`.
   `user.id` (anonymous) and `organization.id` are kept on purpose.
3. **The loader** drops the same keys again, at every depth of nested arrays and maps, skips the same events, and never
   reads span events at all. If it finds anything, `load-otel` prints a warning that names the Collector config.

A test keeps the Collector's list and the loader's list equal, so adding a key to one without the other fails CI.

### Files as the hand-off

The Collector's file exporter appends one line per export to `metrics.jsonl`, `logs.jsonl` and `traces.jsonl` under
`data/raw/otel/`. That folder is raw input: only the Collector writes there, and the loader rebuilds DuckDB from it,
like the backfill rebuilds from transcripts. JSONL files are easy to inspect with `head`, survive a database bug, and
keep the Collector config trivial.

### Grafana

Grafana is a dashboard server. It does not store data; it runs a query against a data source each time a panel loads.
Here the data source is MotherDuck's DuckDB plugin, running DuckDB in memory over the Parquet copies of the ledger (see
[DuckDB as the ledger](02-duckdb.md#one-writer-at-a-time) for why not the ledger itself).

Everything in Grafana is provisioned from files, not clicked together: the data source, the dashboard folder and the
dashboard JSON are mounted read-only, so the dashboard is code, reviewed in pull requests and tested in CI.

## How it is built here

Follow one `api_request` event from Claude Code to a panel.

1. **Claude Code** sends it over gRPC to `127.0.0.1:4317`.
2. **Docker Compose** ([`compose.yaml`](../../compose.yaml)) publishes the Collector's ports on 127.0.0.1 only, so
   nothing else on the network can send or read. The container runs read-only with `no-new-privileges`. The image is
   pinned (`otelcol-contrib 0.166.0`) so an upgrade is a deliberate change.
3. **The Collector** ([`collector/otel-collector.yaml`](../../collector/otel-collector.yaml)) runs the logs pipeline:
   `filter/content` > `attributes/redact` > `resource/redact` > `batch` > `file/logs`. The file exporter has
   `append: true`; without it the file is emptied each time the Collector starts.
4. **`ledger load-otel`** ([`cli.py`](../../src/app/lib/ledger/cli.py)) calls `read_telemetry` in
   [`telemetry/otlp.py`](../../src/app/lib/telemetry/otlp.py). Each line is validated into `LogsLine`, walked down
   resource, scope and record, and turned into an `Event(ts, name, attributes)` with redacted keys removed and resource
   attributes merged in. A line that does not parse is counted, not fatal: the Collector can be stopped halfway
   through a line.
5. **`write_telemetry`** ([`telemetry/store.py`](../../src/app/lib/telemetry/store.py)) loads a raw table with the
   attributes as JSON, then `EVENTS_SQL` builds `otel_events` with typed columns (`cost_usd`, `duration_ms`, the four
   token counts, `tool_name`, `success`, ...) via `TRY_CAST`.
6. **`export_dashboard_data`** ([`ledger/dashboard.py`](../../src/app/lib/ledger/dashboard.py)) copies `otel_events`
   (without the `attributes` column) to `data/processed/dashboard/otel_events.parquet`.
7. **Grafana** ([`grafana/`](../../grafana/)) runs the panel's SQL, for example the "API latency by model" table:
   `SELECT model, quantile_cont(duration_ms, 0.5) ... FROM read_parquet('/ledger/otel_events.parquet') WHERE
   event_name = 'api_request' AND $__timeFilter(ts)`.

### The dashboard

Two rows, at [`grafana/dashboards/token-ledger.json`](../../grafana/dashboards/token-ledger.json):

| Row | Panels | Source table |
|---|---|---|
| History (backfill) | Cost in range, cost per day, cost per project, top 10 expensive sessions, cache hit ratio per day, tokens by model | `transcript_messages`, `sessions` |
| Live (OTel) | Live cost per hour by model, API latency by model (p50, p95), tools (calls, failed %, result size, over 20 KB), errors | `otel_events` |

Every panel's SQL is run against the fixtures in [`tests/ledger/test_dashboard.py`](../../tests/ledger/test_dashboard.py),
with `$__timeFilter` widened to a range that holds every fixture row, so a broken query fails CI instead of showing an empty panel.

## Try it

On the fixtures:

```bash
uv run ledger --db /tmp/demo.duckdb load-otel --source tests/fixtures/otel
# Read 3 files, 3 exports (0 unreadable).
# Wrote 10 metric points, 7 events, 4 spans.
```

On my PC, the full loop:

```bash
uv run ledger backfill                 # creates data/processed/dashboard/ as my user, before Docker does
docker compose up -d
uv run ledger telemetry-env --traces   # paste the env block into ~/.claude/settings.json, restart Claude Code
# run a short session, wait a minute for the metric export
uv run ledger load-otel
# open http://127.0.0.1:3000, first login admin/admin, then change the password
```

Before trusting it, check what arrived, as the spec asks:

```bash
grep -c '"prompt"' data/raw/otel/logs.jsonl        # should be 0
```

And compare the two sources for one session:

```sql
SELECT e.session_id, sum(e.cost_usd) AS otel_cost, any_value(s.cost_usd) AS transcript_cost
FROM otel_events e JOIN sessions s USING (session_id)
WHERE e.event_name = 'api_request' GROUP BY 1;
```

## Gotchas

- **`localhost` can mean IPv6.** On Windows `localhost` may resolve to `::1`, and Compose only publishes on
  `127.0.0.1`. Symptom: no data, no error. Fix: use `127.0.0.1` in the endpoint.
- **Docker creates missing mount folders as root.** If `data/processed/dashboard/` does not exist when Compose starts,
  Docker creates it and the loader may not be able to write there. Run a load first.
- **The Grafana image is the Ubuntu one.** The DuckDB plugin needs glibc, which the default Alpine image lacks.
- **The plugin is unsigned.** Grafana refuses unsigned plugins unless named in
  `GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS`. That is a deliberate, approved exception.
- **The Collector's files only grow.** `load-otel` rereads all of them every run. Fine for months of one person's
  use; add rotation when a load gets slow.
- **Telemetry settings need a restart.** Claude Code reads `env` at start, so an open session keeps its old settings.
- **Subscription cost is an estimate.** `cost_usd` is API-equivalent, the same basis as the backfill.

## Check yourself

1. Why can a repo's `.claude/settings.json` not turn telemetry on?
   <details><summary>Answer</summary>Claude Code only reads the exporter settings from user or managed settings, so a
   cloned repo cannot send my telemetry to its own endpoint.</details>
2. A new Claude Code version adds an attribute `prompt_preview`. Which layer catches it?
   <details><summary>Answer</summary>None automatically: all three use deny lists of known keys. It would be stored.
   This is why the spec asks for a `data-intake-check` on real telemetry, and why new attributes are worth reviewing
   after a Claude Code upgrade.</details>
3. What breaks if `append: true` is removed from the file exporter?
   <details><summary>Answer</summary>Each Collector restart empties the files, so every earlier export is lost and the
   next `load-otel` rebuilds the tables without them.</details>
4. Why is each dashboard query tested in CI?
   <details><summary>Answer</summary>Grafana shows a broken query as an empty or red panel only when opened. The test
   runs every query against the fixtures, so a renamed column fails the build.</details>

## Read more

- [Claude Code monitoring](https://code.claude.com/docs/en/monitoring-usage): the full list of metrics, events,
  attributes and settings.
- [Collector configuration](https://opentelemetry.io/docs/collector/configuration/).
- [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/).
- [`tests/telemetry/test_otlp.py`](../../tests/telemetry/test_otlp.py): redaction, nested scrubbing, bad lines and
  temporality.
- `NOTES.md`, "Decisions": every milestone 2 choice one line each.
