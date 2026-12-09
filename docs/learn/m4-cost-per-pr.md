# Milestone 4: cost per PR

How the ledger turns "this month cost $X" into "this PR cost $Y, merged, and its CI passed". Read it when you want to
understand or change `ledger load-prs` and `ledger prs`.

## Why it matters

A total spend number cannot tell you if you got better at using Claude Code. A month can cost more because you did
more work, not because the work got more expensive. To compare, you need a **unit of work**: a thing that is roughly
the same size each time and has an outcome you can check.

Here the unit is a pull request. A PR has a clear start (the branch), a clear end (merged or closed) and a quality
signal (did CI pass). That gives the three numbers milestone 6 needs for an experiment:

- **cost per PR** (median and spread, since a few huge PRs skew the mean),
- **merge rate** (share of PRs that merged),
- **merge plus CI rate** (merged and the last CI run passed).

If a rule change lowers cost per PR but the merge plus CI rate drops, the rule made work cheaper by making it worse.

This is the same idea companies use in FinOps for AI, under names like "cost per unit of work" or "unit economics":
spend divided by something the business cares about (a ticket, a PR, a customer).

## The ideas

**1. Attribution: which spend belongs to which unit.** Every API call has a cost. The hard part is deciding which PR
it was for. There is no field in the transcript that says "this was for PR 12". You have to infer it from context, and
every inference rule has cases where it is wrong. The goal is a rule that is simple, explainable and right most of
the time, plus a number that tells you how much spend it could not place.

**2. Join keys.** Linking two data sources means finding a value both of them share. Here:

| Transcripts know | GitHub knows | Shared key |
|---|---|---|
| `gitBranch` on every line | the PR's head branch (`head.ref`) | branch name |
| `cwd`, the folder the session ran in | the repo, `owner/name` | the folder's git remote URL |
| the line's timestamp | `created_at`, `merged_at`, `closed_at` | time |

A branch name alone is not enough: `feature/login` can exist in five repos. Branch plus repo plus time is.

**3. Granularity: per message, not per session.** A session is one run of Claude Code. A common pattern is: start on
`main`, look around, create a branch, do the work, open the PR. If the whole session were linked by its first branch,
it would land on `main` and the PR would show $0. So the link is made per API message, using the branch that message
was written on. Only the branch part counts toward the PR.

**4. Time windows.** Branch names get reused. After PR 1 merges, the same branch can be pushed again and a new PR 3
opened from it. A message on that branch is linked to the first PR (by creation time) that was still open when the
message was written. Work before a PR is opened counts toward it, which is usually right: you build first, then open
the PR.

**5. When the transcript does not know the branch.** A session started in a folder that is not a repo (say
`Desktop/programming`) writes `gitBranch: HEAD` on every line, even after it `cd`s into a repo and works on a branch.
The line's `cwd` does follow the `cd`, so the repo is known; only the branch is missing. The branch then shows up in
the session's own commands: `git switch -c feat/x`, `git checkout -b feat/x`, `git push -u origin feat/x`,
`gh pr create --head feat/x`. A push without `-u` is ignored, because `git push origin main` from a feature
branch does not mean the session moved to `main`. The rule: a `HEAD` line takes the last branch the same session moved to, at or before
that line, in the same repo. A line that names a real branch always wins. A worked example, from the test fixture:

| Time | Line's folder | Command | Branch used |
|---|---|---|---|
| 16:00 | `tmp` (not a repo) | `cd alpha && git switch -c feature/w` | feature/w (repo from the `cd`) |
| 17:00 | `tmp/alpha` | none | feature/w |
| 18:00 | `tmp/alpha` | `git push -u origin feature/w` | feature/w |
| 19:00 | `tmp/alpha` | `git switch main` | main, so no PR |

Only the folder, the branch name and a `--repo owner/name` are kept from a command. Everything else is read and
dropped, and a branch name with odd characters is dropped too.

**6. Views instead of tables.** The links are SQL views (`pr_messages`, `pr_costs`, `pr_model_costs`). A view is a
saved query that runs each time you read it. Because the transcripts (`ledger backfill`) and the PRs (`ledger
load-prs`) are loaded by different commands, a table would go stale whenever one is rerun without the other. A view
always reflects both.

**7. CI outcome.** GitHub has two systems for "did the checks pass": check runs (GitHub Actions and most apps) and the
older commit statuses. The ledger reads check runs on the PR's last commit. The endpoint returns only the latest run
of each check, so a flaky test that failed and then passed on re-run counts as passed. The verdict rules: any failed
conclusion is `failed`, otherwise any unfinished run is `pending`, otherwise `passed`; no runs at all is `none`.

**8. Measuring what you could not measure.** The report prints "Cost not linked to any PR" as a share of the window.
That is the honest error bar of the whole method. Work on `main`, research sessions, and sessions in folders that no
longer exist all land there. If it is 70%, cost per PR describes only a small slice of your spend.

## How it is built here

```text
~/.claude/projects/*.jsonl ──backfill──> transcript_messages (git_branch, cwd per line), sessions,
                                          transcript_branch_events (folder, branch from git/gh commands)
                                                    │
every folder ──git remote get-url origin──> repo_folders (cwd, owner/name)
                                                    │
gh api repos/{repo}/pulls ──────────────> prs (head_ref, created/merged/closed, ci)
gh api .../commits/{sha}/check-runs ────┘           │
                                                    v
        message_places ──> message_branches ──> pr_messages ──> pr_costs, pr_model_costs (views)
                                                    │
                                     ledger prs, dashboard Parquet (pr_costs.parquet)
```

The code lives in `src/app/lib/prs/`, the commands in [`src/app/lib/ledger/cli.py`](../../src/app/lib/ledger/cli.py) (`load_prs`, `prs_report`), and the tests in [`tests/prs/`](../../tests/prs/). The test fixture in [`tests/prs/conftest.py`](../../tests/prs/conftest.py) is the best worked example: 5 messages at $1 each, 4 PRs, and a comment saying where each message should land.

- [`fetch.py`](../../src/app/lib/prs/fetch.py) talks to the outside world. It runs `git` to find each folder's remote and `gh api` for PRs and check
  runs. Every external command goes through one function, `_run`, so the tests replace that one function with a fake
  that answers like git and gh would. GitHub's JSON is parsed into Pydantic models that ignore unknown fields, because
  GitHub adds fields over time and that must not break the load.
- [`src/app/lib/transcripts/branches.py`](../../src/app/lib/transcripts/branches.py) reads branch moves out of a
  shell command: it splits on `&&`, `;` and `|`, follows `cd`, `Set-Location` and `git -C`, and knows the git and gh
  forms in the table above. The backfill stores them in `transcript_branch_events`.
- [`store.py`](../../src/app/lib/prs/store.py) writes `repo_folders` and `prs`, then creates the views.
  `message_places` gives each message its repo (from its line's folder), `message_branches` its branch (the line's
  own, or the last command's for `HEAD` lines, picked with `row_number()` over the moves before it), and
  `pr_messages` its PR: same repo and branch, PR still open at the message's time, first PR by creation.
- [`report.py`](../../src/app/lib/prs/report.py) reads `pr_costs` for PRs opened in the window and adds the merge rate, the merge plus CI rate, the
  median cost per merged PR with local sessions, and the unlinked share.

Two small changes outside `prs/`: the transcript parser now keeps `gitBranch` per API call, and `transcript_messages`
has a `git_branch` column.

## Try it

```bash
gh auth status                    # gh must be signed in
uv run ledger backfill            # transcripts first: load-prs needs the session folders
uv run ledger load-prs            # says how many repos, PRs and linked sessions it found
uv run ledger prs --last 30d
```

`load-prs` prints something like `Found 3 GitHub repos in 5 session folders (2 gone or not on GitHub).` and
`Wrote 40 PRs. 6 sessions worked on 12 of them.` `prs` prints one row per PR (`token-ledger#8  merged  passed ...`)
and, under the table, the merge rate, the merge plus CI rate, the median cost per merged PR with sessions, and the
unlinked share.

Then look at the links yourself:

```bash
uv run python -c "import duckdb; con = duckdb.connect('data/processed/ledger.duckdb', read_only=True); print(con.sql('SELECT * FROM pr_model_costs ORDER BY cost_usd DESC LIMIT 10'))"
```

Things to try:

- Pick one PR you remember. Does its session count match what you recall?
- Run `ledger prs --last 7d` and read the unlinked share. Which sessions make it up? (Hint: `transcript_messages`
  rows with no match in `pr_messages`, grouped by `git_branch`.)

## Gotchas

- **Cloud sessions are invisible.** PRs built by Claude Code on the web (like most of this repo's own PRs) have no
  local transcript, so they show 0 sessions and $0. They still count in the merge rate. Compare cost only across PRs
  with sessions.
- **PRs from forks are ignored.** Someone's fork PR from their own `main` would otherwise collect every message I
  wrote on my `main`. A PR counts as a fork when its head repo differs from its base repo.
- **Only my repos are read.** A clone of someone else's project can have thousands of PRs. `load-prs` reads repos
  owned by the signed-in gh user, plus any owner listed in `extra_owners` in `src/app/config/prs/fetch.yaml`.
- **A deleted folder breaks the link.** The repo comes from the folder's git remote, read at `load-prs` time. A
  worktree or clone you deleted cannot be resolved, so its sessions stay unlinked.
- **Inferred branches are a heuristic.** `git checkout x` could be a folder, a plain `git push` names no branch,
  and work before the first branch command in a `HEAD` session stays unlinked. `ledger prs` prints the share of
  linked cost that came through commands, so you can see how much rests on it.
- **Squash merges hide nothing here**, because the link is by branch name, not by commit. But a branch renamed after
  the work was done will not match.
- **Pending CI** shows as `pending` until the checks finish. Rerun `load-prs` later.
- **Cost is an estimate at API list price**, the same as the rest of the ledger, not what a subscription charges.

## Check yourself

1. Why is the link made per message and not per session?

   <details><summary>Answer</summary>Sessions often start on `main` and move to a branch. Linking by the first branch would put the whole session on `main`.</details>

2. A branch `fix/a` had PR 4 merged at 10:00 and PR 9 opened at 15:00. A message on `fix/a` at 12:00: which PR?

   <details><summary>Answer</summary>PR 9. PR 4 had already closed, and PR 9 is the first PR still open at 12:00, even though it was opened later.</details>

3. Why are `pr_costs` and `pr_messages` views and not tables?

   <details><summary>Answer</summary>The transcripts and the PRs are loaded by separate commands. A table built by one would go stale when the other reruns.</details>

4. A PR shows `merged`, CI `failed`. How can that happen, and does it count toward "merged with CI passed"?

   <details><summary>Answer</summary>Someone merged despite red checks, which GitHub allows without branch protection. It does not count.</details>

5. The unlinked share is 60%. Name two kinds of work that could explain it.

   <details><summary>Answer</summary>Work on `main`, `HEAD` sessions that never ran a branch command, sessions in deleted folders, research sessions with no branch, branches that never became a PR.</details>

## Read more

- [docs/spec.md](../spec.md), section 5 (Analysis): the unit of work and the quality signal.
- GitHub REST API (checked December 2026): [list pull requests](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests) and
  [list check runs for a Git reference](https://docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference).
- DuckDB: [window functions](https://duckdb.org/docs/sql/functions/window_functions) (`row_number`) and
  [CREATE VIEW](https://duckdb.org/docs/sql/statements/create_view).
- FinOps Foundation, [FinOps for AI](https://www.finops.org/topic/finops-for-ai/): unit economics for AI spend.
