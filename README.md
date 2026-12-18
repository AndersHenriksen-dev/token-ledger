# Token Ledger

Where my Claude Code tokens and money go, by project, session and model. Spec: [docs/spec.md](docs/spec.md).
New here? [docs/setup/quickstart.md](docs/setup/quickstart.md) goes from a blank Windows PC to a running ledger, and
[docs/setup/tools.md](docs/setup/tools.md) explains every tool it uses. Lessons on how it works and why:
[docs/learn/](docs/learn/README.md).

## How to run

```bash
uv sync
uv run ledger backfill            # read ~/.claude/projects into data/processed/ledger.duckdb
uv run ledger report --last 30d   # cost per project at API list price
uv run ledger waste --last 7d     # waste hits from the six rules, most expensive first
uv run ledger weekly              # write last week's report to outputs/weekly/<year>-W<week>.md
uv run ledger alerts              # check the daily and weekly limits, Windows notification once per limit passed
uv run pytest
```

Budget limits are off until I set them in `src/app/config/ledger/budget.local.yaml` (git-ignored, same keys as
`budget.yaml`). To get alerts without thinking about it, a Windows Task Scheduler task can run
`uv run ledger backfill` and then `uv run ledger alerts` every hour.

Cost per PR (needs the GitHub CLI, signed in with `gh auth login`):

```bash
uv run ledger load-prs            # PRs and CI results of every GitHub repo my sessions ran in
uv run ledger prs --last 30d      # cost per PR opened in the window, with merge and CI outcome
```

Live telemetry (needs Docker Desktop):

```bash
docker compose up -d              # the OTel Collector on localhost:4317 and 4318, writing data/raw/otel/
uv run ledger telemetry-env       # the env block for ~/.claude/settings.json; add --traces for spans (beta)
uv run ledger load-otel           # rebuild otel_metrics, otel_events and otel_spans from data/raw/otel/
```

Cloud sessions (claude.ai/code) keep no transcripts on this PC. They send telemetry to a Cloudflare Worker
(`cloud/worker.js`, D1 table in `cloud/schema.sql`), set up by `uv run ledger telemetry-env --cloud` plus a network
secret on the cloud environment, and the ledger pulls it:

```bash
uv run ledger pull-cloud          # new cloud batches into data/raw/otel/, with CLOUD_OTEL_PULL_TOKEN in .env
uv run ledger load-otel           # then rebuild the otel tables, local and cloud together
```

Company view (milestone 5), against the mock Admin API or a real Console org:

```bash
uv run mock-admin-api             # in a second terminal: a synthetic company on 127.0.0.1:8765
uv run ledger load-admin          # the last 180 days of usage and cost from the mock, then reconcile
uv run ledger load-admin --source real --since 2026-12-01   # the real org, with ANTHROPIC_ADMIN_KEY in .env
uv run ledger reconcile           # rerun the comparison after a new backfill or load-otel
```

The dashboard is Grafana on http://127.0.0.1:3000 (first login admin/admin). It reads Parquet copies of the ledger
that `backfill` and `load-otel` write to `data/processed/dashboard/`, so Grafana never locks the DuckDB file. The second dashboard, "Token Ledger: company view", shows spend per team and person, budget against actual and the reconciliation. Run a load before the first `docker compose up`, so that folder exists
and is yours rather than Docker's.

Prompts, responses and tool content are removed three times: Claude Code redacts them unless an `OTEL_LOG_*` flag is
set, the Collector deletes those attributes and events, and the loader drops them again. `load-otel` says so if it
ever finds any.

The ledger keeps counts, model and tool names, file paths and program names. It never stores prompt, response or
tool text, or full command lines.

Input files go in `data/raw/` and are never edited. Derived data is written to `data/processed/`, results to
`outputs/`. All three are git-ignored, so every result here is reproducible from the input and the code.

## What I built and why

What exists, in the order someone would read it. The design choices worth defending, each with its reason, and what is
deliberately not built.

## Data I did not trust

The problems in the input that could change the answer, with row counts, what was done about each, and the assumptions
that are now baked in. The full list is in [NOTES.md](NOTES.md).

## With one more day

The first thing I would do next and what it would buy. The check that would most raise confidence in the result.
