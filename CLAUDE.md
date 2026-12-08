# CLAUDE.md

Starting point for a Python project. It holds the toolchain, the checks and the way I work, and no domain code: the
first commit is an empty package with green CI. Everything specific to a task is written after the task is known.

## Run things

```bash
uv sync                      # install the toolchain into .venv
uv run pytest                # the tests
uv run pre-commit install    # optional: the same checks plus a secret scan on every commit
uv add <package>             # add a dependency when the work needs it, not before
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest   # what CI checks
```

## Index of `.claude/` and related files

| File | Read it when | What it covers |
|---|---|---|
| [.claude/reference/python-style.md](.claude/reference/python-style.md) | **Before writing or editing any `.py` file** | The single source of truth for Python here: PEP 8 via ruff, typing checked by mypy, Google-style docstrings, Pydantic models at boundaries, module structure, KISS/DRY/LEAN, comments, testing. |
| [.claude/reference/git-workflow.md](.claude/reference/git-workflow.md) | **Before creating a branch, a commit or a pull request** | Branch names (`category/description`), commit messages (`tag(scope): Header`, a body that says why), rebasing instead of merging `main` in, pull request bodies, attribution, and what never gets committed. |
| [.claude/reference/agent-guardrails.md](.claude/reference/agent-guardrails.md) | **Before running git or `gh`**, and before editing `settings.json` | What is allowed, asked and denied here and why, the three enforcement layers, the two rules that make a permission rule fail silently, and what none of it protects. |
| [.claude/reference/git-guide.md](.claude/reference/git-guide.md) | Resolving a rebase conflict, sizing a branch, setting up a machine, or recovering lost work | The human-facing git reference: the daily loop, the two conflict paths, atomic branches and commits, the global settings worth having, and `reflog`, `stash`, `bisect` and `worktree`. |
| [.claude/commands/commit-push-pr.md](.claude/commands/commit-push-pr.md) | Committing and opening a pull request | Command that runs the checks, commits, pushes and opens the pull request by the workflow above. |
| [.claude/commands/full-project-spec.md](.claude/commands/full-project-spec.md) | Starting a project that has time to be specified properly | Command that interviews you into `docs/spec.md`, one subsection at a time. Not the move when the deadline is measured in hours. |
| [src/app/lib/shared/settings.py](src/app/lib/shared/settings.py) | Adding config to a module | `config_for(__name__, Shape)` reads the YAML file at the mirrored path under `config/` and checks it against a `Strict` model. |
| [.claude/skills/data-intake-check/SKILL.md](.claude/skills/data-intake-check/SKILL.md) | **Before building anything on new data** | How to profile the input files, and what to write to `NOTES.md`. |
| [.claude/skills/explain-pr/SKILL.md](.claude/skills/explain-pr/SKILL.md) | Explaining or reviewing a pull request | Four plain-English questions: what changes, the user-facing impact, the edge cases, and three questions for the developer. |
| [.claude/skills/spoken-summary/SKILL.md](.claude/skills/spoken-summary/SKILL.md) | Presenting or handing over finished work | Turning `NOTES.md` and `README.md` into talking points for a three to five minute walkthrough. |
| [.claude/settings.json](.claude/settings.json) | Changing permissions or hooks | Allowed, asked and denied commands, and every hook. `ruff format` and `ruff check --fix` run after each edit; the tests run before Claude stops, and a failing run is sent back to Claude once so it fixes them or says why not; shell commands that would change `data/raw/` are denied. Two rules when editing it: path rules are only consulted as `Edit(...)` and `Read(...)`, so a `Write(...)` or `NotebookEdit(...)` path rule is accepted and never matches; and `Bash(...)` and `PowerShell(...)` are separate namespaces, so a shell rule goes in both. |
| [.vscode/settings.json](.vscode/settings.json) | Opening the repo in VS Code | Interpreter, Git Bash terminal, format and fix on save, Google docstrings, the 120-column ruler and the commit-message lengths, all matching `pyproject.toml` and the git workflow. |
| [.claude/hooks/check_python_style_read.py](.claude/hooks/check_python_style_read.py) | Debugging why a Python edit was blocked | `PreToolUse` hook that blocks editing `.py` files until the style guide has been read in the session. |
| [.claude/hooks/guard_raw_data.py](.claude/hooks/guard_raw_data.py) | Debugging why a shell command was blocked | `PreToolUse` hook on `Bash` and `PowerShell` that denies the obvious spellings of a write, move or delete under `data/raw/`, which the `Edit(...)` deny rule cannot see. |
| [.claude/hooks/run_tests_before_stop.py](.claude/hooks/run_tests_before_stop.py) | Debugging why Claude kept going after it meant to stop | `Stop` hook that runs `pytest` and, on a failure, blocks the stop once and hands Claude the summary. |
| [NOTES.md](NOTES.md) | Continuously, while working | Goal, assumptions, decisions, data I do not trust, next day. The source the spoken summary is built from. |
| [.github/workflows/ci.yml](.github/workflows/ci.yml) | Changing what runs in CI | Three jobs: `changes` works out which tests the commit needs, `checks` runs ruff, mypy and those tests, `secrets` runs gitleaks over the whole history. The uv download cache and `.mypy_cache` are restored between runs. |
| [.github/scripts/select_tests.sh](.github/scripts/select_tests.sh) | Working out why CI ran the tests it did | How a changed module maps to its test file, and every case that falls back to the whole suite. |
| [.pre-commit-config.yaml](.pre-commit-config.yaml) | Changing what runs on commit | The same four checks plus gitleaks, locally, if `pre-commit install` has been run. |

## Rules

- **Say what the job is before writing code.** Read the task, then state the goal in one sentence, the deliverable, and
  what is out of scope. Write all three into `NOTES.md`. If the task is open ended, say how long the work should take
  and what gets cut first.
- **Check the data before building on it.** Run the `data-intake-check` skill on everything in `data/raw/`, and log
  every doubt in `NOTES.md` under "Data I do not trust" with the row counts. Finding a problem after building on it
  costs more than finding it first.
- **Never modify files in `data/raw/`.** It is the input exactly as it arrived, and the permissions in
  `.claude/settings.json` deny writing there. Derived data goes to `data/processed/`, results to `outputs/`. Both are
  git-ignored, so every result has to be reproducible from `data/raw/` and the code.
- **Build the smallest thing that answers the question first.** Make it work end to end, then add a few tests that
  prove it works, then improve it. A half-finished general solution is worth less than a narrow one that runs.
- **Prefer the simplest mechanism that does the job.** A plain function, a script or an existing integration beats an
  agent unless the task needs judgement on unstructured input. Where an agent is the right answer, say in `NOTES.md`
  which part needs judgement and why nothing simpler covers it.
- **Log assumptions and decisions in `NOTES.md` as you go**, not at the end. One line each: what was decided, and the
  reason. An assumption nobody wrote down is indistinguishable from a bug later.
- **Treat personal and sensitive data with care.** Keep it out of logs, printed output, commit messages and files in
  `outputs/` unless the task needs it there. Name the columns that hold it in `NOTES.md`.
- **Never commit secrets or input data.** `.env`, `data/` and `outputs/` are git-ignored. Never read `.env`.
- Personal notes and overrides go in `CLAUDE.local.md` and `.claude/settings.local.json`, which are git-ignored.
  Anything that should apply to anyone working here, especially a hook, goes in the tracked files.
- Python follows [.claude/reference/python-style.md](.claude/reference/python-style.md) in full: types everywhere,
  Google-style docstrings, pure functions with I/O at the edges, modules ordered bottom-up so they read like a book,
  KISS, DRY and LEAN. Two rules from it decide most object shapes here: **Pydantic for anything that crossed a
  boundary** (a file, a request, an argument), parsed once at the edge into a `Strict` model, and
  **`@dataclass(frozen=True, slots=True)` for values the code builds itself**. A module's tunables go in one YAML file
  at the mirrored path under `config/`, read with `config_for(__name__, Shape)`, never as literals in the code.

## Attribution: the agent never credits itself

Anders is the only author of everything here: commits, pull request bodies, comments and docs. No `Co-Authored-By:`
trailer naming a tool, agent or model, no "Generated with" line, and no text that says an AI tool built or helped with
the work. Never override `user.name`, `user.email` or `--author`.

## Writing style (everything that is not Python)

- Never use em dashes anywhere: README, notes, docs, comments, commit messages. Use commas, colons, full stops or
  parentheses.
- Plain English, short sentences, numbers instead of adjectives, no hype words. `README.md` and `NOTES.md` in first
  person singular.
- Write about the code and the results as they are now, not about how they got there. Leave out what was tried and
  dropped, unless a reader needs it to avoid going back to it.

## Git

Follow [.claude/reference/git-workflow.md](.claude/reference/git-workflow.md) in full, with
[agent-guardrails.md](.claude/reference/agent-guardrails.md) for what needs asking and
[git-guide.md](.claude/reference/git-guide.md) for everything a human does by hand: one branch per task named
`category/description-with-dashes`, commits as `tag(scope): Header` with a body that says why and not how, one working
step per commit, rebase onto `main` and never merge it in, squash merge. Author is
`Anders Henriksen <anhenr.dev@gmail.com>`, never overridden. The
[commit-push-pr](.claude/commands/commit-push-pr.md) command runs the whole sequence. An agent opens a pull request when
the task asks for one, and never merges it.

## Layout

```text
.claude/              how Claude works here: style guide, git workflow, commands, skills, hooks, permissions
data/
|-- raw/              the input exactly as it arrived: read only, git-ignored
`-- processed/        derived data, rebuildable from raw/ and the code: git-ignored
outputs/              results meant to be read or handed over: git-ignored
docs/                 longer writing, once there is some. `/full-project-spec` writes `docs/spec.md`
src/app/
|-- lib/shared/       the config reader, and where the project reads and writes
`-- config/shared/    one YAML file per module under lib/, at the same path
tests/shared/         the tests for those modules, at the same path again
NOTES.md              goal, assumptions, decisions, data I do not trust, next day
```

A module, its config and its tests sit at the same path under `lib/`, `config/` and `tests/`, which is also how CI
decides which tests a commit needs. Add an area when there is code for it: `shared/` is the only one the template
ships, because an empty folder is worse than no folder. The same goes for `docs/`, which is listed above so that
writing lands in one predictable place, and created by whatever first writes to it. The three git-ignored folders are
the exception: their `.gitkeep` is what makes the structure survive a clone.
