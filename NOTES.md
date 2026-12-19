# Notes

Written while working, not afterwards. The README and the spoken summary are built from this file.

## Goal

Show where my Claude Code tokens and money go, what was wasted, and whether a rule or model change made work cheaper without making it worse. Full spec: [docs/spec.md](docs/spec.md).

- **Deliverable:** a local OTel Collector, DuckDB ledger, Grafana dashboard, weekly report and budget alerts, run with `docker compose up` and `uv run ledger`.
- **Out of scope:** multi-user, cloud hosting, SaaS, employer data. Cloud session telemetry was added on 18 December 2026 through a small Cloudflare receiver.
- **Time:** tier S (milestones 1 and 2) first, about 2 weekends. Tiers M and L after; the company view and experiment get cut first.

## Assumptions

One line each: what I am taking to be true, and why nothing in the input settles it.

- Transcript format is Claude Code's own and undocumented; the parser reads only the fields it needs and ignores the rest, so a new Claude Code version adds fields without breaking the backfill.
- An API response is identified by its message id. Claude Code writes one line per content block with the same id, and early lines can carry partial output counts, so I take the largest count per id.
- A resumed or forked session copies earlier lines into a new file. I count each message id once, owned by the first file in sorted order.
- Cache writes with no 5m/1h split (older transcripts) are priced as 5-minute writes, the default TTL.
- Claude Code sends metric points as delta by default, and `ledger telemetry-env` sets delta explicitly, so cost points can be summed. `load-otel` warns when it sees cumulative points.
- Claude Code sends most event numbers as strings; typed columns use `TRY_CAST`, so a value that does not parse is NULL rather than a failed load.
- Project is the last folder of the session's working directory. Two repos with the same folder name merge.
- A message belongs to a PR when its branch is the PR's head branch, its line's folder is a clone of the PR's repo (from `git remote get-url origin`), and it was made before the PR closed. Work on a branch before the PR opened counts toward it.
- A line's `cwd` follows the session when it `cd`s into another folder, but its `gitBranch` stays `HEAD` when the session started outside a repo. For those lines the branch comes from the session's own commands: the last `git switch`, `git checkout -b` or `-t`, `git push -u <remote> <branch>` or `gh pr create --head` at or before the message, in the same repo (any repo when the line's own folder is not one). A push without `-u` is ignored: `git push origin main` from a feature branch says nothing about where the session is. Heredoc bodies and quoted text are not read as commands, and a `cd ~` or `cd $X` makes the folder unknown until the next plain `cd`. A line that names a real branch always wins over a command.

## Decisions

One line each: what I chose, and the reason. Include the options I chose against where that is the interesting part.

- Learning first, tool second, portfolio last.
- One public repo; real telemetry and transcripts stay in git-ignored `data/` and `outputs/`. A second private repo adds sync work, no safety.
- Collector plus DuckDB, Grafana on top: I learn the pieces instead of a packaged backend.
- Cloud sessions (claude.ai/code, project threads) keep no transcripts on my PC and my subscription never shows in the Admin API, so their only record is OTel. They send OTLP http/json to a Cloudflare Worker (`cloud/worker.js`) that stores each export in D1; `ledger pull-cloud` writes new batches into `data/raw/otel/` as `<signal>-cloud-<first>-<last>.jsonl`, and `load-otel` reads them with the Collector's files. Rejected: reading old sessions through the session-events tools (about 8k tokens per 100 events, with every prompt in them) and the Admin API (no subscription use).
- The receiver has two tokens: an ingest token, saved as a network secret on the Default cloud environment so the cloud proxy adds it and no session can read it, and a pull token in my `.env`. The ingest token can only write.
- Past cloud sessions come from each session's own totals (`external_metadata.usage` in the sessions API: input, output, cache read, cache write, cost at list price), loaded by `ledger load-cloud` into `cloud_sessions`. `claude --teleport` copies are not used: the biggest drift thread had 101.7M tokens in the cloud and 57.5M in its copy.
- A cloud session's project is its claude.ai project, read from the project chat it hangs from (title `Project coordinator ("<name>")`), else its first repository. A thread can list five repositories, and the first is often not the one it worked on.
- Cloud totals have no per-day split, so the report and Grafana count a cloud session on the day it was last active.
- Remote Control sessions (`environment_kind` bridge) are left out of `cloud_sessions`, since they ran on my PC and their transcripts already count.
- Session ids were found in PR bodies and comments, commit messages and the desktop app's local data, plus every project chat a thread points to. A thread with no PR, no commit and no trace in the app is missed.
- Cloud rows carry `ledger.source=cloud` (from `OTEL_RESOURCE_ATTRIBUTES`) and export every 30 s, because a cloud container can be reclaimed soon after its last turn.
- The receiver stores the export body as sent, so D1 holds `user.email`. The loader drops it on read, like every other redacted key, and D1 is in my own Cloudflare account.
- Traces (beta) on from milestone 2.
- Unit of work is a PR; quality signal is merged plus CI passed.
- Admin API: a mock with a synthetic company plus a small real Console spend, since my subscription use never shows there.
- Real out-of-pocket cost is $0: the Admin API test uses the monthly API credits that come with Max, with no purchased credits or auto-reload.
- Budget alerts optional, amounts set from the milestone 1 baseline.
- Public findings as percentages only, never raw dollars.
- Milestone 1 rebuilds every table on each backfill: simple, idempotent, and fast enough for one person's history.
- Prices live in `config/ledger/prices.yaml`, matched by longest model-id prefix. An unknown model gets no cost and is reported as unpriced, never guessed.
- From git and gh commands the ledger keeps the folder, the branch name and a `gh --repo owner/name`, nothing else (`transcript_branch_events`). Branch names must look like branch names (letters, digits, `./+-_`, at most 100 characters), so an odd argument is dropped, not stored. I approved this on 9 December 2026.
- Shell commands keep only the program name (`cd x && uv run pytest` is `pytest`); `VAR=value` prefixes are dropped and odd names become `other`, so no argument or secret is stored.
- Mock Admin API (`uv run mock-admin-api`, localhost:8765) serves a seeded synthetic company: 4 teams as workspaces, 16 users, one production key per team, June to November 2026 hourly. Same seed, same ids and numbers, so tests and dashboards stay stable.
- The mock mirrors the analytics `usage` and `cost` endpoints (beta `analytics-usage-cost-2026-08-24`) plus `workspaces`, `users`, `api_keys` and `me`. Team budgets come from `/mock/budgets`, a mock-only path, because the real API has no team budgets.
- Mock costs use `config/ledger/prices.yaml`, so mock and transcript costs share one price table. No discounts: `amount` equals `list_amount`.
- Two planted spikes (Data Science in September, Growth in November) are the only months over budget, so budget alerts have a known answer.
- Collector: otelcol-contrib 0.166.0 (pinned) in Docker Compose, ports published on 127.0.0.1 only, file exporter writing one JSONL file per signal to `data/raw/otel/`.
- Redaction in three layers: Claude Code's own defaults, the Collector's `attributes/redact` and `filter/content` processors, and the loader's `redacted_keys` and `dropped_events`. A test keeps the Collector and loader lists equal. The Collector only deletes top-level keys; the loader also scrubs them inside nested array and map values. `error` is dropped too, though `api_error` messages are usually harmless: `error_type` and `status_code` stay, and they are enough for the error-loop rule.
- `user.email`, `host.name` and the `process.*` resource keys (owner is my Windows user name, paths hold it too) are deleted in the Collector; `user.id` (anonymous) and `organization.id` stay.
- OTel tables keep every non-redacted attribute as JSON and pull typed columns out in SQL, so a new Claude Code attribute is kept without a code change.
- `load-otel` rebuilds the three `otel_*` tables from all files each run, like the backfill. It never touches the transcript tables.
- Traces stay opt-in (`ledger telemetry-env --traces`): spans are a Claude Code beta. Span events are never read, since `tool.output` lives there.
- The repo and version attributes are turned on (`OTEL_METRICS_INCLUDE_REPOSITORY`, `OTEL_METRICS_INCLUDE_VERSION`) so cost splits per repo without the path heuristic.
- Grafana 13.4 (Ubuntu image, the plugin needs glibc) with MotherDuck's DuckDB plugin 0.4.6 (0.4.0 does not load in Grafana 13), which is unsigned and allowed by name. I approved that.
- Grafana reads Parquet copies in `data/processed/dashboard/`, written after every load and swapped in by rename. A DuckDB file allows one writing process, so a plugin holding `ledger.duckdb` open would block the loaders. The copies leave out `sessions.cwd` and the raw attribute JSON.
- Every dashboard query is run against the fixtures in a test, with `$__timeFilter` widened, so a broken panel fails CI.
- Waste rules are SQL over the transcript tables, not OTel: transcripts cover all history and every tool call has a file path or program, and adding OTel would count the same sessions twice.
- Waste cost of tool output: a token of output is written to the cache once and then read on every later call in the same conversation, capped at 50 calls (`max_calls_in_context`) because a compact drops it. 4 bytes per token.
- Repeated reads and test re-runs count only from the threshold on (the 3rd read or run), because the 2nd is often legitimate after an edit. Error loops count every call after the first failure, which told the model something.
- Low cache hit is priced as the shortfall to 50% cache reads, at the gap between the input and cache read rates.
- Expensive subagent is priced as its cost minus the same tokens at Sonnet 5.5 rates (`cheaper_price_key`).
- No LLM judge: every rule decides from counts and sizes. One would only be needed to tell a useful re-read from a wasted one, and the threshold covers that well enough for a weekly look.
- Days and weeks are local (`Europe/Copenhagen`, ISO weeks from Monday); the ledger stays UTC. `tzdata` is a dependency because Windows Python has no time zone database.
- Budget amounts are personal dollars and the repo is public, so they live in a git-ignored `budget.local.yaml`; the tracked file has the limits off.
- Budget alerts use a Windows toast through Windows PowerShell 5.1 with PowerShell's own app id, so nothing is installed or registered. Each breach notifies once (state in `data/processed/budget_alerts.json`); a failed toast tries again next run.
- The weekly report runs the rules live instead of reading `waste_hits`, so it works on a ledger built before the table existed.
- Tool results count each image as 6,400 bytes (about 1,600 image tokens at 4 bytes per token), not its base64 size. On my data 34 of the 36 reads in the biggest huge output hit were PNGs, overstated about 10 times.
- A working directory under `.claude/worktrees/` belongs to the repo before `.claude`, so worktree subagents are not their own project.
- `waste_hits.detail` holds file base names (never full paths) and program names; it is exported for Grafana like `sessions.project`.
- Company view: `ledger load-admin` reads the mock (default) or the real org with one client; only the base URL and key differ, so code proven on the mock runs on the real API.
- The client uses the standard library (`urllib`), not an SDK: five GET endpoints do not need one, and I see every header and page.
- Usage and cost are read per UTC day, grouped by workspace, actor, model, product and speed (the API's limit of 5; speed because fast mode doubles the price), in 31-day chunks, 1,000 rows a page.
- API answers are parsed with `extra="ignore"`, not `Strict`: a field Anthropic adds must not break the load. Config stays `Strict`.
- The Admin key comes from `ANTHROPIC_ADMIN_KEY` in the environment or `.env`, read by `pydantic-settings` as a `SecretStr`. It is never printed or stored.
- A team is a workspace. Budgets come from the mock's `/mock/budgets`; the real API has none, so real workspaces show no budget.
- A part-covered month is projected to its end at the same daily rate. That is the number a budget alert should watch.
- Reconciliation is per UTC day and model, Claude Code spend only, OTel first and transcripts where OTel has no row. Reasons are fixed SQL rules, no LLM: presence, timing and token totals already explain each gap.
- `admin_price_check` prices the Admin API's own tokens with `prices.yaml`. On the mock the gap is under 1e-8, which shows the two share one price table.
- Actor emails are never stored, only names. On the real org the name is mine, which stays in git-ignored `data/`.
- Cost per PR is linked per message, not per session: a session often starts on `main` and moves to a branch, and only the branch part is PR work.
- The repo comes from each folder's git remote, not the folder name, so two clones with the same folder name stay apart. A folder that is gone or has no GitHub remote links to nothing.
- A reused branch name (merged, then reopened as a new PR) sends each message to the first PR, by creation time, that was still open when the message was written.
- PRs opened from a fork are never linked: their branch name (often `main`) says nothing about my work. A fork is a PR whose head repo is not its base repo.
- Two PRs open at once from the same branch (say to `main` and to a release branch): the older one takes every message. Rare for me, so left as is.
- `load-prs` reads only repos owned by the signed-in gh user or `extra_owners` in `config/prs/fetch.yaml`. A clone of someone else's project (AndroidAPS has thousands of PRs) made a load take 10 minutes and time out, and none of its PRs are mine.
- `load-prs` skips a repo that `gh` cannot read (renamed, deleted, rate limit) and says so; the other repos still load.
- The link is a set of views (`pr_messages`, `pr_costs`, `pr_model_costs`), so `backfill` and `load-prs` can run in any order.
- CI is the latest check runs on the PR's head commit: any failed conclusion is `failed`, any unfinished run is `pending`, no runs is `none`. Commit statuses (the older status API) are not read.
- `load-prs` asks GitHub for every PR of each repo, plus one check-runs call per PR: fine for my repos, slow for a repo with thousands of PRs.
- The unlinked share in `ledger prs` counts messages in the window, while a PR's cost includes work on its branch before the window. The two are close, not on exactly the same basis.
- Sensitive columns: `transcript_tool_calls.file_path` and `sessions.cwd` hold local paths, including my user name. They stay in git-ignored `data/`, and the dashboard's Parquet files there too. `transcript_messages.cwd` and `transcript_branch_events.folder` hold local paths too, and are left out of the dashboard files. `transcript_messages.git_branch` and `prs.title` are my own branch names and PR titles: not personal, but they can name private work, so they also stay local.

## Data I do not trust

From the `data-intake-check` skill, plus anything else noticed while building. One bullet per problem:

- What is wrong.
- How many rows, and how to find them again (the column and the filter).
- What was done: handled, ignored on purpose, or still open.
- The assumption that is now baked in, if there is one.

Problems that can change an answer go first.

- Real transcripts not profiled yet. The build used a synthetic fixture (`tests/fixtures/transcripts`), because `~/.claude` is not reachable from the cloud session. Still open: run `uv run ledger backfill` on my PC, check the skipped-line counts it prints, and check one session by hand.
- No real telemetry profiled yet. The fixture `tests/fixtures/otel` was written by the real Collector from synthetic Claude Code-shaped exports; field names follow the monitoring docs (December 2026), not captured traffic. Still open: turn telemetry on, run one session, run `data-intake-check` on `data/raw/otel/`, and confirm no prompt or tool text arrives.
- The Collector appends to its files, so they grow without limit and `load-otel` rereads all of them. Fine for one person for months; add rotation if a load gets slow. A Collector crash mid-line glues the next export onto the fragment, losing one export, which `load-otel` reports as one unreadable line.
- OTel cost and transcript cost are not reconciled yet. Both will cover the same sessions once telemetry is on; check `otel_events` cost per `session_id` against `sessions.cost_usd`.
- Long-context surcharges are only in the price table for Sonnet 4/4.5 (above 200K) and Haiku 5.5 (above 100K). Other models with a long-context rate are under-costed for prompts above the threshold. Find them: `transcript_messages` where input plus cache tokens is above 200,000.
- Haiku 5.5 cache read and write rates are taken as 0.1x, 1.25x and 2x input; the docs I checked give only input and output.
- Fast mode is priced as 2x for Opus 5.5, Opus 5 and Fable 5.2, read from `usage.speed`. If older transcripts lack that field, fast calls are costed at standard rates.

- Waste estimates are rough by design. Test re-runs cannot tell a full suite from one test: the ledger keeps only the program name. A compact earlier than 50 calls makes tool output costs too high. Check: compare `waste_hits` for one real session against the transcript by hand.
- Rules can overlap: one large repeated read counts in repeated read and huge output. The weekly total is an upper bound and says so. An error loop costs a message once per tool, so parallel failing calls of two tools in one message count twice. Tool output is priced at the 5 minute cache write rate, low when the session uses 1 hour caching.
- Waste hits are dated by their first occurrence, so a session that spans midnight on Sunday lands in the week it started.

- The mock's response shapes come from the Usage and Cost API docs (December 2026). Details the docs do not show are guesses: the `api_actor` object (`api_key_id`, `name`), the list envelope and key fields for `users` and `api_keys`, and whether empty buckets are returned (the mock leaves them out). Check against one real response in milestone 5.
- The mock does not enforce the real "within the last 365 days, not before 2026-01-01" rule, so old ranges that work on the mock can fail on the real API.
- Cost per PR only sees local sessions. PRs built in cloud sessions (claude.ai/code) show 0 sessions and $0, so the cost of a cloud-built PR is not measured. `ledger prs` prints how many PRs have local sessions.
- Before branch moves were read from commands, 77% of 90 days' cost on my PC was not linked to any PR, mostly sessions started in a folder that is not a repo. After, on 9 December 2026: 95 of 253 PRs have local sessions and the unlinked share is 59%; 43% of linked cost came through commands. I spot-checked the 5 PRs with the most inferred calls against git history: 4 clearly right, 1 (a branch that also held earlier training work) probably right.
- Command parsing is a heuristic: `git checkout x` with no dot is read as a branch (it could be a folder), a plain `git push` names no branch, and work done before the first branch command in a HEAD session stays unlinked.
- Mock usage is hourly. A `1m` bucket puts the whole hour at its first minute.
- Reconciliation on the real Console org (10 December, 3 tiny calls made with a Console API key on 9 December): both billed day-model rows match OTel to within $0.000001, and the price check matches too. Every other local row is "local only" (11 rows) or "not in the Admin API yet" (2 rows), as expected for subscription use. On the mock nothing can match, since the synthetic people are not me.
- Days are UTC on both sides. A session that crosses midnight UTC is split the same way in OTel and the Admin API, but a timestamp written in local time anywhere would shift a day.
- Model ids: the real API reports the same ids as Claude Code, date suffix included (`claude-haiku-4-5-20251001`), so day and model join cleanly.
- Claude Code with a Console API key shows as `user_actor` with product `claude_code`, not as `api_actor`.
- The real workspace list came back empty, while usage carried a `wrkspc_` id. Probably the default workspace, which the list leaves out. The team then shows as the raw id. Still open: confirm, and label it.
- The API's `session_id` is a Managed Agents dimension, so reconciliation cannot go per Claude Code session; day and model is the finest shared key.
- `admin_price_check` uses standard rates: a daily row cannot tell which requests were over a long-context threshold, so long-context use shows as a price gap.

## Next day

The first thing I would do with more time, and what it would buy. Then the check that would most raise confidence in
the result.
