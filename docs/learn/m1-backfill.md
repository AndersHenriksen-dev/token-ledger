# Milestone 1: the backfill

## Why it matters

Telemetry only covers sessions after it is turned on. Claude Code has kept a transcript of every session I ever ran,
with exact token counts per API call. The backfill turns that history into a cost ledger in one command, so the first
question ("where did the money go last month?") has an answer on day one.

Done means: `uv run ledger backfill` builds the tables, `uv run ledger report --last 30d` prints cost per project,
tests pass on a synthetic fixture, and one real session has been checked by hand.

## The ideas

### What a transcript is

Claude Code writes one JSONL file per session under `~/.claude/projects/<folder>/<session-id>.jsonl`. The folder name
is the working directory with separators replaced (`C--Users-someone-code-alpha`). Subagents get their own files under
`<session-id>/subagents/`. Each line is one JSON object. The ones that matter:

```json
{"type": "assistant", "sessionId": "aaaa...", "timestamp": "2026-12-01T10:00:06Z", "cwd": "C:\\...\\alpha",
 "gitBranch": "feature/x", "isSidechain": false, "requestId": "req_1",
 "message": {"id": "msg_A1", "model": "claude-opus-4-5-20251101",
             "content": [{"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "uv run pytest -q"}}],
             "usage": {"input_tokens": 10, "output_tokens": 120, "cache_read_input_tokens": 1000,
                       "cache_creation_input_tokens": 200, "cache_creation": {"ephemeral_5m_input_tokens": 200}}}}
{"type": "user", "sessionId": "aaaa...", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1",
 "content": "3 passed", "is_error": false}]}}
```

- An `assistant` line is (part of) one API response. Its `usage` is what that call cost in tokens.
- A `tool_use` block is the model asking to run a tool. The matching `tool_result` comes back in a later `user` line,
  linked by `tool_use_id`.
- Other line types (`summary`, `system`, file snapshots) carry no usage and are skipped.

The format is Claude Code's own and undocumented. It changes between versions.

### Three traps in the counts

1. **One response, many lines.** Claude Code writes one line per content block, all with the same `message.id`. In the
   fixture, `msg_A1` has a text line with `output_tokens: 5` and a tool line with `output_tokens: 120`. Summing lines
   double counts the prompt; taking the first line under counts output. The parser takes the largest value of each
   count per message id.
2. **Resumed and forked sessions.** `claude --resume` and forks copy earlier lines into a new file. The same message id
   then appears in two files. The parser counts each id once, owned by the first file in sorted order.
3. **Synthetic messages.** Claude Code writes some assistant lines itself, with model `<synthetic>`. They had no API
   call behind them and are dropped.

### Reading without keeping content

Transcripts hold everything: prompts, responses, file contents, commands with their arguments. The ledger must not.
The parser reduces each line to counts and names:

- **Text is never declared.** The Pydantic models in `parse.py` have no field for message text, so it is discarded the
  moment a line is parsed.
- **Tool results are measured, then dropped.** Only `result_bytes` and `is_error` survive.
- **Shell commands keep only the program name.** `cd alpha && API_KEY=FAKE_VALUE uv run pytest -q` becomes `pytest`:
  split on `&&`, `||`, `;` and `|`, skip `cd`, drop `NAME=value` prefixes, unwrap `uv run`, `npx` and similar. A
  program name that is long, has many digits or odd characters becomes `other`, because it is more likely a token than a
  program.
- **File paths are kept** for `Read`, `Edit` and similar tools, because "same file read 3 times" is a waste rule. They
  hold my user name, so they stay in git-ignored `data/`.

### Tolerant parsing at an unstable boundary

Everywhere else the repo uses `Strict` models that refuse unknown fields. Here the models use `extra="ignore"`: a new
Claude Code version that adds a field must not break the backfill. A line that is not JSON, or not a transcript line,
is counted and skipped, and the backfill prints both counts.

## How it is built here

Data moves through three files.

1. [`transcripts/parse.py`](../../src/app/lib/transcripts/parse.py)
   - `transcript_files` finds every `*.jsonl` under the source, subagents included, sorted so ownership of a duplicated
     message id is stable.
   - `_read_lines` validates each line into an `Entry` and counts the bad ones.
   - `read_transcripts` keeps three dicts: API calls by message id (merged with `_merge`), tool calls by tool use id,
     tool results by tool use id. At the end it joins results onto tool calls.
   - `project_name` is the last folder of `cwd`. Windows paths are parsed as Windows paths on any OS, so tests agree on
     Linux and Windows.
   - Output: lists of frozen dataclasses `ApiCall`, `ToolCall`, `Session`.
2. [`ledger/prices.py`](../../src/app/lib/ledger/prices.py) prices each `ApiCall`. See
   [token economics](01-llm-token-economics.md#pricing-one-call).
3. [`ledger/store.py`](../../src/app/lib/ledger/store.py) writes the tables in one transaction:
   - `prices`: the price table as loaded, so a query can see which rates were used.
   - `transcript_messages`: one row per API call with its four counts, `price_key` and `cost_usd`.
   - `transcript_tool_calls`: one row per tool use with name, file path, program, input and result size, error flag.
   - `sessions`: built in SQL from the other two (`SESSIONS_SQL`), so a session's totals can never disagree with its
     messages.

[`ledger/report.py`](../../src/app/lib/ledger/report.py) is one SQL query: messages joined to sessions, filtered by
time, grouped by project.

Config: [`config/transcripts/parse.yaml`](../../src/app/config/transcripts/parse.yaml) holds the shell tool names,
wrappers, skipped programs and the "looks like a secret" limits.
[`config/ledger/cli.yaml`](../../src/app/config/ledger/cli.yaml) holds the source folder and the database name.

## Try it

```bash
uv run ledger --db /tmp/demo.duckdb backfill --source tests/fixtures/transcripts
```

Expected:

```text
Read 4 files, 13 lines (1 not JSON, 0 not a transcript line).
Wrote 5 API calls, 2 tool calls, 3 sessions.
No price for claude-future-9: 1 calls left out of cost.
```

13 lines become 5 API calls: one line is a summary, one is broken on purpose, one is `<synthetic>`, `msg_A1` is split
over two lines, and session `cccc...` repeats `msg_A1` as a resumed session would. Then look at the reduction:

```sql
SELECT tool_name, file_path, program, input_bytes, result_bytes, is_error FROM transcript_tool_calls;
-- Bash  NULL  pytest  90  8  false     <- the API_KEY=... prefix and the arguments are gone
-- Read  C:\Users\someone\code\alpha\src\main.py  NULL  62  42  true
```

On my PC, check one real session by hand: pick a short one, open its JSONL, add the four counts for each distinct
`message.id` (largest value per id), and compare with its row in `sessions`.

```sql
SELECT session_id, api_calls, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd
FROM sessions ORDER BY started_at DESC LIMIT 5;
```

## Gotchas

- **Summing transcript lines double counts.** Always group by `message.id` first.
- **`--resume` copies history.** Without the dedupe a resumed session would count its past twice.
- **Unpriced models.** A new model id shows up as "No price for ...". Add it to `prices.yaml` and rerun; the rebuild
  applies it to all history.
- **Project names collide.** Two repos with the same folder name merge into one project. Milestone 2's
  `OTEL_METRICS_INCLUDE_REPOSITORY` gives a better key for live data.
- **Large histories.** Inserting row by row would take minutes. `replace_table` in
  [`shared/tables.py`](../../src/app/lib/shared/tables.py) sends one list per column and inserts them with `unnest` in
  a single statement. See [DuckDB as the ledger](02-duckdb.md).

## Check yourself

1. A response has three lines with `output_tokens` 5, 120 and 120. What does the ledger store?
   <details><summary>Answer</summary>120, the largest. The lines are parts of one response, and early lines carry
   partial counts.</details>
2. Why does the parser ignore unknown fields here when the rest of the repo forbids them?
   <details><summary>Answer</summary>The transcript format is undocumented and changes with Claude Code releases. A
   new field must not stop the backfill. Config files are mine, so a typo there should fail loudly.</details>
3. What would leak if the parser stored the full command line?
   <details><summary>Answer</summary>Arguments and environment prefixes, which can hold tokens, keys, paths and
   private names. The fixture's `API_KEY=FAKE_VALUE` is the test for this.</details>
4. Why is `sessions` built in SQL rather than in Python?
   <details><summary>Answer</summary>So its totals are always derived from `transcript_messages` and can never
   disagree with them.</details>

## Read more

- [`tests/transcripts/test_parse.py`](../../tests/transcripts/test_parse.py): every trap above has a test.
- [`tests/fixtures/transcripts/`](../../tests/fixtures/transcripts/): small enough to read in full.
- `NOTES.md`, "Assumptions": the parsing assumptions one line each.
