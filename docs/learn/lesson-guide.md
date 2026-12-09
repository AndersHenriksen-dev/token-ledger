# How to write a lesson

A lesson is for one reader: me, months from now, having forgotten the details. It should get me from "what is this
folder" to "I could change this safely" in 15 to 30 minutes.

## File names

- Milestone lessons: `mN-short-topic.md`, one per milestone, written in the same pull request as the milestone or right
  after it. Taken so far: `m1-backfill.md`, `m2-live-telemetry.md`, `m3-waste-and-report.md`, `m4-cost-per-pr.md`,
  `m5-company-view.md`. Milestone 6 (the first experiment) gets `m6-first-experiment.md`.
- Concept lessons: `NN-short-topic.md`, numbered in the order they were added. Use one when an idea is used by more
  than one milestone (OpenTelemetry, token economics) and would bloat a milestone lesson.
- Add the lesson to the table in [README.md](README.md), in reading order, and say which spec learning goal it serves.

## Sections

Use these headings, in this order. Leave one out only when it would be empty.

1. **Why it matters.** The question this part answers, in 2 or 3 sentences. What would go wrong without it.
2. **The ideas.** The concepts needed to understand the code, explained from scratch. This is the teaching part:
   take the space it needs, use small worked examples with real numbers, and draw the data flow when there is one.
3. **How it is built here.** A walk through the code in the order data moves through it. Name files with links from
   the repo root, such as [`src/app/lib/transcripts/parse.py`](../../src/app/lib/transcripts/parse.py), and the
   function names. For each design choice, the reason. Do not paste large blocks of code; point at it.
4. **Try it.** Commands and SQL to run on the synthetic fixtures or my real data, and what the output should look
   like.
5. **Gotchas.** The traps that cost time to find, each with its symptom and its fix.
6. **Check yourself.** 3 to 5 questions. Answers in a collapsed `<details>` block under each question.
7. **Read more.** Official docs and the code or tests worth reading next.

## Rules

- No em dashes. Commas, colons, full stops or parentheses.
- Plain English, short sentences, numbers instead of adjectives.
- Describe the code as it is on `main`, not how it got there. When the code changes, change the lesson in the same
  pull request.
- No real data: no dollar amounts, session ids, paths or project names from my own ledger. Use the fixtures, or
  percentages.
- Facts about Claude Code, OpenTelemetry or the Anthropic APIs change. Link the doc they came from and say when it was
  checked.
- `python` code blocks are checked by `ruff format` in CI. Run `uv run ruff format docs/learn` before committing.
- Keep a lesson under about 400 lines. Split it into a concept lesson if it grows past that.
