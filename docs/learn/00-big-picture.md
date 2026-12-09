# The big picture

## Why it matters

Token Ledger answers three questions about my own Claude Code use:

1. Where did the tokens and money go, by project, session, PR, model and tool?
2. What was wasted: repeated reads, re-run tests, error loops, huge tool outputs, cache misses?
3. Did a change help: when I change a rule, a model or a hook, did cost per PR go down while the work stayed good?

Without the ledger, my rules against waste ("read files in part", "subagents on Haiku") are guesses. With it, each
rule is a claim I can test.

## The ideas

### Two sources for the same activity

Claude Code leaves two traces of every session on my PC:

| Source | When it exists | What it gives | Milestone |
|---|---|---|---|
| Transcripts in `~/.claude/projects/**/*.jsonl` | Always, for every session I ever ran | Every message with its token counts, every tool call with its input | 1 |
| OpenTelemetry export | Only after I turn it on | Live metrics, events (one per API call, tool result, error) and traces | 2 |

Transcripts give history. Telemetry gives detail the transcripts lack (latency, Claude Code's own cost estimate,
success flags, spans) and arrives as it happens. The ledger holds both side by side, so they can be checked against
each other.

### Everything is rebuilt from the raw input

Every loader drops its tables and writes them again from the input files. Running a command twice gives the same
ledger. This is called idempotent, and it means:

- A bug fix in a parser is applied to all history by running the command again.
- `data/processed/` can be deleted at any time. Nothing in it is precious.
- The input folders (`~/.claude/projects` and `data/raw/otel/`) are never written by the code.

### Cost is an estimate at API list price

I use Claude Code on a Max subscription, so I do not pay per token. The ledger prices every call as if it ran on the
API. That number is still the right one to compare: it moves when the work gets more or less expensive, even though
my bill does not.

## How it is built here

```text
Claude Code ──OTLP──> OTel Collector (Docker) ──JSONL──> data/raw/otel/
                                                             │ ledger load-otel
~/.claude/projects/*.jsonl ──── ledger backfill ─────────────┤
                                                             v
                                           data/processed/ledger.duckdb
                                                             │ copied after every load
                                                             v
                                     data/processed/dashboard/*.parquet ──> Grafana (Docker)
```

The repo, by folder:

| Folder | What lives there |
|---|---|
| [`src/app/lib/transcripts/`](../../src/app/lib/transcripts/) | Reading transcripts into API calls, tool calls and sessions (milestone 1) |
| [`src/app/lib/telemetry/`](../../src/app/lib/telemetry/) | Reading the Collector's files, writing the `otel_*` tables, the settings snippet (milestone 2) |
| [`src/app/lib/ledger/`](../../src/app/lib/ledger/) | The `ledger` command, the price table, the report, the Parquet export for Grafana |
| [`src/app/lib/shared/`](../../src/app/lib/shared/) | Reading config files, project paths, the fast table writer |
| [`src/app/lib/mock_admin/`](../../src/app/lib/mock_admin/) | A fake Admin API with a synthetic company (milestone 5) |
| [`src/app/config/`](../../src/app/config/) | One YAML file per module, at the same path. Every tunable lives here, not in code |
| [`collector/`](../../collector/) | The Collector's config |
| [`grafana/`](../../grafana/) | The data source, the dashboard provisioning and the dashboard JSON |
| [`tests/fixtures/`](../../tests/fixtures/) | Synthetic transcripts and Collector output, so every test runs without my data |

One pattern repeats in every module: input crosses a boundary (a file, a request) and is parsed once into a Pydantic
model. After that, the code passes frozen dataclasses around. A module's settings come from
`config_for(__name__, Shape)` in [`settings.py`](../../src/app/lib/shared/settings.py), which reads the YAML at the
mirrored path and checks it against a `Strict` model, so a misspelled key fails at import, not halfway through a run.

### The commands

| Command | Reads | Writes |
|---|---|---|
| `uv run ledger backfill` | `~/.claude/projects` | `prices`, `transcript_messages`, `transcript_tool_calls`, `sessions` |
| `uv run ledger load-otel` | `data/raw/otel/` | `otel_metrics`, `otel_events`, `otel_spans` |
| `uv run ledger report --last 30d` | the ledger | cost per project, printed |
| `uv run ledger telemetry-env` | config | the settings block that turns telemetry on, printed |
| `docker compose up -d` | `compose.yaml` | starts the Collector and Grafana |

## Try it

```bash
uv sync
uv run ledger --db /tmp/demo.duckdb backfill --source tests/fixtures/transcripts
uv run ledger --db /tmp/demo.duckdb report --last 36500d
uv run ledger --db /tmp/demo.duckdb load-otel --source tests/fixtures/otel
```

The fixtures hold 3 sessions in 2 projects. Then open the ledger and look around:

```bash
uv run python -c "import duckdb; c = duckdb.connect('/tmp/demo.duckdb'); print(c.sql('SHOW TABLES'))"
```

## Gotchas

- **The cost is not my bill.** It is API list price. On Max, the real marginal cost of a session is $0.
- **Nothing real is in git.** `data/` and `outputs/` are git-ignored. If a lesson or a test needs data, it uses the
  fixtures.

## Check yourself

1. Why does the ledger keep both transcripts and telemetry when they describe the same sessions?
   <details><summary>Answer</summary>Transcripts cover all history and every tool input; telemetry only exists after
   it is turned on but adds latency, success flags, Claude Code's own cost estimate and spans. Keeping both also lets
   one check the other.</details>
2. What happens if I delete `data/processed/`?
   <details><summary>Answer</summary>Nothing is lost. `ledger backfill` and `ledger load-otel` rebuild it from the
   raw input.</details>
3. Where would a new threshold for a module go?
   <details><summary>Answer</summary>In that module's YAML file under `src/app/config/`, at the path that mirrors the
   module, with a field added to its `Strict` config model.</details>

## Read more

- [docs/spec.md](../spec.md), sections 1 to 4.
- `NOTES.md`, the "Decisions" list.
- [`cli.py`](../../src/app/lib/ledger/cli.py): about 140 lines that show every command end to end.
