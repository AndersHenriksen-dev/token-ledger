# Milestone 3: waste, the weekly report and budget alerts

Milestones 1 and 2 answer "where did the money go?". This one answers "how much of it was wasted, and what do I change
to stop it?". It adds three things on top of the ledger: six waste rules, a weekly Markdown report, and optional
daily and weekly spend limits that raise a Windows notification.

## Why it matters

A cost number on its own does not tell you what to do. $40 in a week might be fine or might be half waste. The useful
question is which behaviour cost money without buying anything: the agent reading the same file five times, running
the whole test suite after every edit, or looping on the same failing command. Each of those has a concrete fix, often
one line in `CLAUDE.md`.

In a company this is the core of FinOps for AI: cost per unit of work, waste by cause, and a budget that warns before
the bill arrives instead of after.

## The ideas

### Where an agent's tokens really go

Every call to the model sends the whole conversation so far: system prompt, `CLAUDE.md`, tool definitions, every
message and every tool result. The model's answer is short compared to that. So the expensive part of an agent is
not what it writes but what it keeps re-sending.

That is why tool output matters so much. A 20 KB file read is about 5,000 tokens. It is not paid for once: it sits in
the conversation and is sent again with every later call until a compact drops it.

### Prompt caching, the discount that makes agents affordable

The API can cache the start of a prompt. On the next call, the part that matches the cache is billed as a cache
read, which costs 10% of the normal input price or less (5% for Opus 5.5 and Sonnet 5.5). Writing a new part into
the cache costs a bit more than normal input: 1.25x for a 5 minute cache, 2x for 1 hour.

So the cost of one token of tool output, from the moment it enters the conversation, is roughly:

```text
one cache write  +  one cache read on every later call
```

For Sonnet 5.5 that is $2.50 per million to write, then $0.10 per million per later call. Fifty later calls make the
reads ($5.00) worth twice the write. This is the formula every tool-output rule uses.

A cache only helps if the start of the prompt stays the same. Changing `CLAUDE.md`, the tools or the model in the
middle of a session, or starting a new session for the same task, throws the cache away and pays full input price
again. The low cache hit rule catches sessions where that happened a lot.

### Rules before judges

Each waste rule is a plain threshold on counts and sizes: "the same file read 3 or more times in one session". A
rule is cheap, gives the same answer every time, and can be checked by hand. An LLM judge would be slower, cost
tokens itself and need its own evaluation. It only earns its place where a rule cannot decide, for example telling a
useful re-read (the file changed) from a wasted one. For a weekly look at my own habits, a threshold is good enough,
so there is no judge here.

### An estimate you can redo by hand

Every hit carries an estimated wasted cost in USD at API list price. The estimates are deliberately simple, and each
is written next to its threshold in [`src/app/config/waste/rules.yaml`](../../src/app/config/waste/rules.yaml). A rough number you can check beats a precise
one you cannot. The point is to rank causes, not to bill anyone.

### Gaps and islands

The error loop rule needs "5 or more failures in a row from the same tool". SQL has no loop, so it uses a classic
trick called gaps and islands. Number every tool call in the conversation (`n`), and separately number the calls
within each (tool, failed) group (`k`). Inside an unbroken run of the same tool failing, both numbers go up by one
each step, so `n - k` stays constant. That constant is the run's id: group by it and count.

```text
n:     1  2  3  4  5  6  7
tool:  E  E  E  B  E  E  E      (E = Edit failing, B = Bash)
k:     1  2  3  -  4  5  6
n - k: 0  0  0  -  1  1  1      two runs of 3, not one run of 6
```

### Local time for people, UTC for data

The ledger stores every timestamp in UTC, because the sources do and UTC never jumps. People think in local days and
weeks, and "Monday" in Copenhagen starts at 23:00 UTC on Sunday in winter and 22:00 UTC in summer. So the code
turns a local day or ISO week into UTC bounds once, at the edge ([`periods.py`](../../src/app/lib/ledger/periods.py)), and queries with those.
ISO weeks start on Monday, and week 1 is the week with the year's first Thursday, so `2026-W01` starts on 29 December
2025.

### Budgets that warn once

An alert that fires every hour after the limit is passed gets ignored. Each breach has a key such as `day:2026-12-08`
or `week:2026-W50`, and a small state file remembers which keys already notified. A key is only written after the
notification was actually shown, so a failed toast tries again on the next run.

## How it is built here

```text
transcript_messages ─┐
transcript_tool_calls├─> lib/waste/rules.py ──> waste_hits table ──> Grafana (Parquet copy)
prices ──────────────┘           │
                                 ├──> lib/ledger/weekly.py ──> outputs/weekly/2026-W50.md
sessions ────────────────────────┘
transcript_messages ──> lib/ledger/budget.py ──> Windows toast, once per breach
```

- **[`src/app/lib/waste/rules.py`](../../src/app/lib/waste/rules.py)**: one SQL query per rule. A shared piece of SQL works out what one token of each tool
  call's output costs: it counts the later calls in the same conversation (main session or one subagent) with a
  window function, caps them at 50, and applies the write plus reads formula with that message's prices.
  `write_waste` stores the hits in `waste_hits`, which `ledger backfill` rebuilds every run.
- **[`src/app/lib/ledger/periods.py`](../../src/app/lib/ledger/periods.py)**: local days and ISO weeks as UTC bounds.
- **[`src/app/lib/ledger/weekly.py`](../../src/app/lib/ledger/weekly.py)**: the report. Cost, calls, sessions and cache share against the week before; cost per
  project; total waste by rule and the 3 biggest hits with the command that reopens the session
  (`claude --resume <id>`); one fix, the configured fix for the rule that wasted the most; and any budget passed.
- **[`src/app/lib/ledger/budget.py`](../../src/app/lib/ledger/budget.py)**: spend per local day and week, limits from `budget.local.yaml`, and the toast. The toast
  is a short Windows PowerShell 5.1 script that uses the Windows notification classes with PowerShell's own app id,
  so nothing is installed. The text is passed in environment variables, never pasted into the script, so nothing in
  it can run as code.

The six rules and how each is priced:

| Rule | Fires when | Wasted cost |
|---|---|---|
| Repeated read | Same file read 3+ times in a session | Output of the 3rd and later reads, at the write plus reads rate |
| Test re-runs | Same test runner started 3+ times | Output of the 3rd and later runs, same rate |
| Huge tool output | A result over 20 KB | The bytes past 20 KB, same rate |
| Low cache hit | Under 50% cache reads, session over 10 calls | Shortfall to 50%, at input price minus cache read price |
| Error loop | Same tool fails 5+ times in a row | Full cost of the calls after the first failure |
| Expensive subagent | Opus subagent writing under 2,000 tokens in total | Its cost minus the same tokens at Sonnet 5.5 prices |

The spend number is the transcript ledger's cost. OTel reports cost for the same sessions, so adding both would count
everything twice.

## Try it

```bash
uv run ledger backfill                # also rebuilds waste_hits
uv run ledger waste --last 7d         # every hit, most expensive first
uv run ledger weekly                  # last full week to outputs/weekly/
uv run ledger weekly --week 2026-W49  # a given week
uv run ledger alerts                  # check the limits now
```

Set limits by creating `src/app/config/ledger/budget.local.yaml`:

```yaml
daily_usd: 20
weekly_usd: 80
state_file: budget_alerts.json
toast_app_id: '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
```

Pick the amounts from your own history: run `uv run ledger report --last 30d`, and set the daily limit somewhere
around your busiest normal day.

To look at the hits directly:

```sql
-- duckdb data/processed/ledger.duckdb
SELECT rule, count(*) AS hits, round(sum(wasted_usd), 2) AS usd FROM waste_hits GROUP BY rule ORDER BY usd DESC;
```

## Gotchas

- **The ledger keeps only the program name of a shell command**, so `pytest tests/test_x.py` and `pytest` look the
  same. Test re-runs therefore counts targeted re-runs too, which are the good habit.
- **Compacts are invisible to the cost formula.** Tool output dropped by a compact stops costing anything, but the
  rule keeps counting reads up to the 50 call cap. Estimates are high for sessions with compacts.
- **A hit is dated by its first occurrence.** A session that runs past Sunday midnight lands in the week it started.
- **Windows Python has no time zone database.** Without the `tzdata` package, `ZoneInfo("Europe/Copenhagen")` fails
  on Windows while every test passes on Linux.
- **The toast needs Windows PowerShell 5.1** (`powershell.exe`), not PowerShell 7 (`pwsh`), which cannot load the
  Windows notification classes this way. Focus assist hides toasts, but they still land in the notification centre.
- **Images are not text.** A screenshot or PNG read is stored as base64, 10 or more times bigger than the image
  tokens the model sees. The parser counts each image as `image_bytes` (6,400, about 1,600 tokens) from
  [`src/app/config/transcripts/parse.yaml`](../../src/app/config/transcripts/parse.yaml). Without it, huge output
  was mostly screenshots.
- **Worktree subagents looked like their own project.** A subagent with worktree isolation runs in
  `<repo>/.claude/worktrees/agent-...`, so the last folder named the agent. The parser takes the folder before
  `.claude/worktrees`.
- **Unpriced models give hits with $0 waste.** The hit is real; only the price is missing from `prices.yaml`.

## Check yourself

1. A 40 KB text file is read on call 10 of a 30 call Sonnet 5.5 session. Roughly what did that read cost?
   <details><summary>Answer</summary>About 10,000 tokens: one cache write at $2.50 per million ($0.026) plus 19 cache
   reads at $0.10 per million ($0.019), so about $0.045. The model's answer to it is small next to that.</details>
2. Why does starting a fresh session for every small question raise cost even when each session is short?
   <details><summary>Answer</summary>Each new session pays a cache write for the system prompt, `CLAUDE.md` and tool
   definitions again, instead of reading them from the cache at 5 to 10% of the input price.</details>
3. In the gaps and islands example, what would `n - k` look like if the Bash call in the middle also failed?
   <details><summary>Answer</summary>Bash is in its own (tool, failed) group, so the Edit numbers do not change:
   `n - k` is still 0, 0, 0, then 1, 1, 1. Two Edit runs of 3, because another tool sits between them.</details>
4. Why are budget amounts kept in a git-ignored file instead of `budget.yaml`?
   <details><summary>Answer</summary>The repo is public and the amounts are my real spend. The tracked file ships
   with the limits off, and `budget.local.yaml` replaces it when it exists.</details>
5. Why does a screenshot count as 6,400 bytes and not its real size?
   <details><summary>Answer</summary>The transcript stores it as base64 text, often 50 KB or more, but the model sees
   it as image tokens, about 1,600 for a typical screenshot. Counting the base64 made image waste about 10 times too
   big.</details>

## Read more

Prices and cache rates were checked against the docs in December 2026.

- Prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- Pricing, including cache rates: https://platform.claude.com/docs/en/about-claude/pricing
- Claude Code costs and how to reduce them: https://code.claude.com/docs/en/costs
- DuckDB window functions, which the gaps and islands trick is built from:
  https://duckdb.org/docs/stable/sql/functions/window_functions
- ISO week dates: https://en.wikipedia.org/wiki/ISO_week_date
- Windows toast notifications: https://learn.microsoft.com/en-us/windows/apps/design/shell/tiles-and-notifications/adaptive-interactive-toasts
- Every rule on a planted case, with the cost worked out by hand:
  [`tests/waste/test_rules.py`](../../tests/waste/test_rules.py)
