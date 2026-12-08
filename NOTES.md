# Notes

Written while working, not afterwards. The README and the spoken summary are built from this file.

## Goal

Show where my Claude Code tokens and money go, what was wasted, and whether a rule or model change made work cheaper without making it worse. Full spec: [docs/spec.md](docs/spec.md).

- **Deliverable:** a local OTel Collector, DuckDB ledger, Grafana dashboard, weekly report and budget alerts, run with `docker compose up` and `uv run ledger`.
- **Out of scope:** multi-user, cloud hosting, SaaS, cloud session telemetry, employer data.
- **Time:** tier S (milestones 1 and 2) first, about 2 weekends. Tiers M and L after; the company view and experiment get cut first.

## Assumptions

One line each: what I am taking to be true, and why nothing in the input settles it.

## Decisions

One line each: what I chose, and the reason. Include the options I chose against where that is the interesting part.

- Learning first, tool second, portfolio last.
- One public repo; real telemetry and transcripts stay in git-ignored `data/` and `outputs/`. A second private repo adds sync work, no safety.
- Collector plus DuckDB, Grafana on top: I learn the pieces instead of a packaged backend.
- Local sessions only; cloud sessions would need a public OTLP endpoint.
- Traces (beta) on from milestone 2.
- Unit of work is a PR; quality signal is merged plus CI passed.
- Admin API: a mock with a synthetic company plus a small real Console spend, since my subscription use never shows there.
- Budget alerts as Windows notifications plus a line in the weekly report. Start at $40/day, $200/week API-equivalent, $150 per milestone for building this, $10/month real Console spend; reset daily and weekly to median week minus 10% after the backfill baseline.
- Public findings as percentages only, never raw dollars.

## Data I do not trust

From the `data-intake-check` skill, plus anything else noticed while building. One bullet per problem:

- What is wrong.
- How many rows, and how to find them again (the column and the filter).
- What was done: handled, ignored on purpose, or still open.
- The assumption that is now baked in, if there is one.

Problems that can change an answer go first.

## Next day

The first thing I would do with more time, and what it would buy. Then the check that would most raise confidence in
the result.
