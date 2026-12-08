# Token Ledger: specification

Token Ledger shows where my Claude Code tokens and money go, what was wasted, and whether a change to my rules or
models made work cheaper without making it worse. It runs on my own PC, for my own work.

## 1. Goal and what I learn

**Goal:** answer three questions about my own Claude Code use.

1. Where did the tokens and money go, by project, session, PR, model and tool?
2. What was wasted: repeated file reads, re-run test suites, loops on one error, huge tool outputs, cache misses?
3. Did a change help: when I change a CLAUDE.md rule, a model choice or a hook, did cost per PR go down while PRs
   still merged and tests still passed?

**Priorities:** learning first and a tool I use every week second. The public repo is a side effect.

**What I learn**, roughly in milestone order:

- OpenTelemetry: metrics, logs (events) and traces, OTLP, the Collector, and where the data lands.
- LLM economics: input, output, cache read and cache write tokens, prompt caching, model pricing.
- Agent behaviour: what a coding agent does tool by tool, and how rules and hooks change it.
- FinOps for AI in a company: the Claude Admin API (usage, cost, Claude Code analytics), budgets per team,
  chargeback, alerts and cost per unit of work.
- Experiment design: a fair before and after comparison on noisy data.

## 2. Scope and milestones

**In scope:** one user (me), my Windows PC, local Claude Code sessions, Python, Docker Compose, DuckDB, Grafana.

**Out of scope:** multi-user, cloud hosting, SaaS, team features for real people, telemetry from cloud Claude Code
sessions, any employer code, data or usage.

The plan is tier L. I ship tier S first and decide on the next tier after it. Every milestone is usable on its own.
Times assume heavily AI-assisted work and will likely come in shorter.

| Tier | Milestone | What it gives me | Estimate |
|---|---|---|---|
| S | 1. Backfill | One command turns `~/.claude/projects` transcripts into cost and tokens per session, project and day | 1 weekend |
| S | 2. Live telemetry | OTel on, Collector running, metrics, events and traces stored, first Grafana dashboard | 1 weekend |
| M | 3. Waste and report | Rule-based waste detector, weekly report, budget alerts | 1 to 2 weekends |
| M | 4. Cost per PR | Sessions linked to PRs, cost per PR, merge and test outcome | 1 weekend |
| L | 5. Company view | Admin API client, a mock Admin API with a synthetic company, a real Console org with a small spend, reconciliation | 2 weekends |
| L | 6. First experiment | One rule change measured before and after, written up | 1 weekend |

## 3. Data sources

| Source | What it gives | Used from |
|---|---|---|
| Claude Code OpenTelemetry | Live metrics, events and traces for every local session | Milestone 2 |
| Local transcripts (`~/.claude/projects/**/*.jsonl`) | History from before telemetry, files read, command types (first word, such as `pytest`), token counts per message | Milestone 1 |
| GitHub API (`gh`) | PRs, merge state and CI result, to link cost to outcome | Milestone 4 |
| Mock Admin API | Synthetic company: teams, users, API keys, budgets, months of usage and cost | Milestone 5 |
| Real Admin API (Console org) | Usage and cost for a small real API spend | Milestone 5 |

**OpenTelemetry facts the design relies on** (checked against the Claude Code monitoring docs, December 2026):

- Turned on with `CLAUDE_CODE_ENABLE_TELEMETRY=1`, `OTEL_METRICS_EXPORTER=otlp`, `OTEL_LOGS_EXPORTER=otlp`,
  `OTEL_EXPORTER_OTLP_PROTOCOL` and `OTEL_EXPORTER_OTLP_ENDPOINT`, set in my user settings `env` block. A repo's
  `.claude/settings*.json` cannot turn the exporters on or redirect them.
- Metrics used: `claude_code.cost.usage`, `claude_code.token.usage` (type: input, output, cacheRead, cacheCreation),
  `claude_code.session.count`, `claude_code.lines_of_code.count`, `claude_code.commit.count`,
  `claude_code.pull_request.count`, `claude_code.active_time.total`. Cost and token metrics carry `model`,
  `query_source`, `effort`, `agent.name` and `skill.name`.
- Events used: `claude_code.user_prompt`, `claude_code.api_request` (model, cost_usd, duration_ms, ttft_ms, the four
  token counts, cache 5m and 1h split), `claude_code.tool_result` (tool_name, success, duration_ms,
  tool_input_size_bytes, tool_result_size_bytes), `claude_code.api_error`.
- Every record has `session.id`. `prompt.id` links all events from one prompt.
- Traces (beta): `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1` and `OTEL_TRACES_EXPORTER=otlp`. Spans:
  `claude_code.interaction`, `claude_code.llm_request`, `claude_code.tool`, `claude_code.tool.execution`.
- Cost is an estimate. On my subscription it is what the work would have cost at API prices, not what I paid.

**Admin API facts** (checked against the Usage and Cost API docs, December 2026):

- `GET /v1/organizations/analytics/usage` and `/cost`, beta header `analytics-usage-cost-2026-08-24`, Admin API key.
- Group by up to 5 of `model`, `workspace_id`, `api_key_id`, `actor`, `product`, `session_id` and others, in `1m`,
  `1h` or `1d` buckets. Data usually lands within 4 hours and can take 24.
- Needs a Console organization. My Claude Code runs on a claude.ai subscription, so my Claude Code use will not show
  there. The real Admin API part covers a small API spend I create on purpose; the company story uses the mock.

## 4. Architecture and storage

```text
Claude Code ──OTLP──> OTel Collector ──file exporter (JSONL)──> data/raw/otel/
~/.claude/projects/*.jsonl ───────────────────────────────────┐
GitHub API ───────────────────────────────────────────────────┤
Admin API (mock or real) ─────────────────────────────────────┤
                                                              v
                                      loaders (Python) ──> data/processed/ledger.duckdb
                                                              │
                              ┌───────────────────────────────┼──────────────────────┐
                              v                               v                      v
                         Grafana dashboard          weekly report (Markdown)   budget alerts
```

- **Collector:** the OpenTelemetry Collector (contrib) in Docker Compose, OTLP receiver on `localhost:4317`, file
  exporter writing JSONL per signal. Only the Collector writes there; the code treats it as read-only input and
  rebuilds DuckDB from it.
- **Storage:** one DuckDB file. Tables: `otel_metrics`, `otel_events`, `otel_spans`, `transcript_messages`,
  `transcript_tool_calls`, `sessions`, `prs`, `admin_usage`, `admin_cost`, `prices`. Views on top for dashboards.
- **Loaders:** idempotent. Running one twice gives the same tables.
- **Prices:** a YAML price table per model and token type, so transcript tokens can be costed the same way OTel does.
- **Grafana:** in the same Compose file, reading DuckDB through a DuckDB data source plugin. If the plugin proves
  unreliable on Windows, the fallback is a small Streamlit app over the same views.
- **Run it:** `docker compose up` for the stack, `uv run ledger <command>` for loaders, report and checks.

## 5. Analysis

**Unit of work: one PR.** Sessions are linked to a PR through the branch and repo in the transcript and the PR count
events. Sessions with no PR are reported per session.

**Cost per PR:** sum of `cost_usd` for all sessions linked to the PR, plus tokens by type and model.

**Quality signal:** the PR merged, and its CI passed on the last run.

**Waste rules** (thresholds in config, first versions):

| Rule | Trigger |
|---|---|
| Repeated read | Same file read 3 or more times in one session |
| Test re-runs | Full test suite run 3 or more times in one session |
| Huge tool output | A tool result over 20 KB |
| Low cache hit | Cache read share of input under 50% for a session over 10 requests |
| Error loop | 5 or more turns in a row with a failing tool result of the same type |
| Expensive model for small work | Opus used for a subagent with under 2,000 output tokens (`min_opus_output_tokens`) |

Each hit gets an estimated wasted cost. An LLM judge is only added where a rule cannot decide, and `NOTES.md` will say
which part needs judgement and why.

**Experiments:** pick one rule change, collect at least 2 weeks before and 2 weeks after, compare cost per PR (median
and spread) and merge plus CI rate. The write-up states the sample size and says plainly when the difference is noise.

## 6. Outputs

- **Dashboard (Grafana):** cost per day, per project and per PR; top 10 expensive sessions with their main waste
  reason; cache-hit ratio over time; waste by type; tokens by model.
- **Weekly report:** a Markdown file in `outputs/`: what the week cost, the 3 biggest wastes with session links, and
  one concrete fix.
- **Budget alerts:** an optional daily and weekly limit in config, in API-equivalent estimated cost. Passing one shows
  a Windows notification and adds a line to the weekly report. Amounts are set from the milestone 1 baseline.
- **Company view (milestone 5):** spend per team and user, budget vs actual, and the gap between OTel and Admin API
  numbers with the reason.

## 7. Privacy, security and definition of done

**Privacy:**

- Prompt, response and tool content stay redacted: `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`,
  `OTEL_LOG_TOOL_CONTENT` and `OTEL_LOG_RAW_API_BODIES` stay unset.
- The transcript loader keeps counts, file paths, tool names, command types and sizes only. It never stores message
  text or full command lines.
- Traces carry no tool content unless `OTEL_LOG_TOOL_CONTENT=1`, which stays unset. Milestone 2 starts with a
  `data-intake-check` on the first spans to confirm no prompt or tool text arrives.
- All real data lives in `data/` and `outputs/`, which are git-ignored. Nothing leaves my PC.
- The repo is public. It holds code, synthetic sample data and findings as percentages, never my raw dollar numbers.

**Security:** no secrets in git. The Admin API key lives in `.env` (git-ignored). The Collector listens on localhost
only. The secret scan in CI and pre-commit stays on.

**Real cost of the project** (money paid on top of my Claude Max plan):

| Item | Cost |
|---|---|
| Claude Code work building and running it | $0, covered by Max |
| OTel Collector, DuckDB, Grafana OSS, Docker Desktop (personal use), Python, uv | $0 |
| GitHub public repo and Actions minutes | $0, Actions is free on public repos |
| Hosting, domain | $0, nothing is hosted |
| API usage for the real Admin API test (milestone 5) | $0, paid from the monthly API credits that come with Max |
| **Total** | **$0** |

Guards: no purchased credits and no auto-reload in the Console, so spend stops when the Max credits run out (they expire each billing cycle); any LLM judge runs through Claude Code on Max, not the
API; no paid extra usage on the Max plan.

**Definition of done, milestone 1:**

- `uv run ledger backfill` reads `~/.claude/projects` and builds the transcript tables and `sessions`.
- `uv run ledger report --last 30d` prints cost per project for the last 30 days.
- Tests run on a synthetic transcript fixture and pass in CI.
- The numbers for one real session are checked by hand against the transcript.

**Definition of done, each later milestone:** the command or dashboard in the table in section 2 works on real data,
tests pass on synthetic data, and `NOTES.md` lists what I do not trust.
