# Agent behaviour

## Why it matters

Claude Code is an agent: it decides, step by step, which tool to call next. Its cost is driven less by how hard a task
is than by how it goes about it: how many steps, how much it reads, how often it reruns things, whether it gets stuck.
The ledger records those steps. Reading them is how I find out what my rules and hooks actually change.

## The ideas

### The agent loop

Every session runs the same loop:

```text
my prompt
   │
   v
model call ──> text only? ──yes──> reply to me, wait for the next prompt
   │ no: one or more tool_use blocks
   v
Claude Code runs the tools (Read, Edit, Bash, Grep, ...)
   │
   v
tool_result blocks go back into the conversation ──> model call ──> ...
```

One prompt from me can trigger 1 or 50 model calls. Each call resends the whole conversation (see
[token economics](01-llm-token-economics.md#a-model-is-stateless-so-every-call-resends-the-conversation)), so each
extra step costs more than the one before.

### Tools, in cost terms

| Tool | What it does | What it adds to the context |
|---|---|---|
| `Read` | Reads a file, optionally a range of lines | The file content. A 2,000-line file is tens of thousands of tokens |
| `Grep`, `Glob` | Search content or file names | Matching lines or names, usually small |
| `Edit`, `Write` | Change files | Small: the diff or a confirmation |
| `Bash`, `PowerShell` | Run a command | Whatever the command prints. A verbose test run can be 50 KB |
| `Agent` (`Task` in older versions) | Starts a subagent | Only the subagent's final summary |

The expensive pattern is a large tool result early in a long session: it is paid again on every later call.

### Subagents

A subagent is a separate conversation with its own context, started by the main agent with a task description. It can
read 30 files, and only its short summary comes back. That keeps the main context small, at the cost of the
subagent's own calls. A subagent can also run on a cheaper model.

In transcripts, subagent lines have `isSidechain: true` and an `agentId`, and live in
`<session-id>/subagents/agent-<id>.jsonl`. In telemetry, `query_source` and `agent_id` on events (and `agent.name` on cost and token metrics) tell them apart.

### Context limits and compaction

When the conversation nears the model's context window, Claude Code compacts it: it summarises the history and
continues from the summary. After that, the next call writes a new, shorter prompt to the cache. A session that
compacts often was too long for one task.

### What changes the behaviour

| Lever | Where | How it changes cost |
|---|---|---|
| Rules | `CLAUDE.md`, loaded into every prompt | Instructions such as "read files in part" or "print only failures" shape which tools are called and how. The file itself is paid on every call, usually from cache |
| Hooks | `.claude/settings.json` | Programs Claude Code runs at fixed points. A `PreToolUse` hook can block a tool call; a `PostToolUse` hook can run a formatter; a `Stop` hook can make the agent keep going |
| Model choice | Settings, `/model`, subagent definitions | Opus 5.5 costs 4 times Haiku 4.5 per token, and 40 times Haiku 5.5 |
| Permissions | `.claude/settings.json` | A denied tool call is a wasted round trip and a retry |

This repo's own `.claude/settings.json` is a live example: a `PreToolUse` hook blocks Python edits until the style
guide is read, `PostToolUse` runs `ruff` after each edit, and a `Stop` hook runs the tests and sends a failure back
once. Each one adds steps. Whether they save more than they cost is exactly what milestone 6 can measure.

## How it is built here

The ledger captures the loop from both sources:

- **Transcripts** ([`parse.py`](../../src/app/lib/transcripts/parse.py)): `transcript_messages` has one row per model
  call with `is_sidechain` and `agent_id`; `transcript_tool_calls` has one row per tool use with `tool_name`,
  `file_path`, `program` (the first real program of a shell command), `input_bytes`, `result_bytes` and `is_error`.
- **Events**: `otel_events` rows with `event_name = 'tool_result'` carry `tool_name`, `success`, `duration_ms` and
  `tool_result_size_bytes`.
- **Spans** (beta): `claude_code.interaction` is one prompt; under it, `claude_code.llm_request` is a model call and
  `claude_code.tool` and `claude_code.tool.execution` are a tool call and its run. `parent_span_id` gives the tree.

## Try it

On my real ledger. Tool mix, and how much each tool pushes into the context:

```sql
SELECT tool_name, count(*) AS calls, round(avg(result_bytes) / 1024, 1) AS avg_kb,
       round(100.0 * count(*) FILTER (WHERE is_error) / count(*), 1) AS error_pct
FROM transcript_tool_calls GROUP BY 1 ORDER BY calls DESC;
```

Files read 3 or more times in one session (milestone 3's first waste rule):

```sql
SELECT session_id, file_path, count(*) AS reads
FROM transcript_tool_calls WHERE tool_name = 'Read'
GROUP BY ALL HAVING count(*) >= 3 ORDER BY reads DESC;
```

What shell commands I let the agent run most:

```sql
SELECT program, count(*) FROM transcript_tool_calls WHERE program IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 15;
```

Share of cost spent in subagents, and on which models:

```sql
SELECT is_sidechain, model, round(sum(cost_usd), 2) AS cost FROM transcript_messages GROUP BY ALL ORDER BY cost DESC;
```

One prompt as a tree, from traces:

```sql
SELECT name, span_id, parent_span_id, duration_ms, status FROM otel_spans ORDER BY start_ts;
```

## Gotchas

- **A big result is not always waste.** Reading a large file once can be the cheapest way to do the task. Waste is
  reading it three times, or printing 50 KB when 1 KB would do.
- **Errors are not all loops.** One failed test run is normal. Five failures of the same kind in a row is a loop.
- **Rules cost tokens too.** A long `CLAUDE.md` is in every prompt. Usually it is served from cache, at 0.05x to 0.1x.

## Check yourself

1. Why does a subagent that reads 30 files often make the session cheaper?
   <details><summary>Answer</summary>The 30 files go into the subagent's context, not the main one. The main
   conversation only receives a summary, so its later calls do not carry the files.</details>
2. Which column tells a subagent's API call apart from the main conversation in `transcript_messages`?
   <details><summary>Answer</summary>`is_sidechain` (true for subagents), with `agent_id` naming which one.</details>
3. A `Stop` hook reruns the tests and sends failures back. How could that raise and lower cost?
   <details><summary>Answer</summary>It adds a test run and at least one more model call to every session. It can
   save cost by catching a failure while the context is still loaded, instead of in a new session later.</details>

## Read more

- [Claude Code hooks](https://code.claude.com/docs/en/hooks).
- [Claude Code subagents](https://code.claude.com/docs/en/sub-agents).
- [`.claude/settings.json`](../../.claude/settings.json) and [`.claude/hooks/`](../../.claude/hooks/) in this repo.
- [Milestone 3](m3-waste-and-report.md), which turns these queries into waste rules.
