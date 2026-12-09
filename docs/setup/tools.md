# Every tool and technology in Token Ledger

One entry per tool: what it is in plain words, why this project uses it, where it is configured here, the commands you
will actually type, and the traps. Install steps live in [quickstart.md](quickstart.md); this page explains.

The deeper ideas (OpenTelemetry, token pricing, DuckDB, agent behaviour) have their own lessons in
[docs/learn/](../learn/README.md).

## At a glance

| Tool | What for here | Needed for | Installed by |
|---|---|---|---|
| [PowerShell](#powershell-and-the-terminal) | Typing every command | Everything | Comes with Windows |
| [winget](#winget) | Installing the other tools | Setup | Comes with Windows (App Installer) |
| [Git](#git) | Getting the code, version history | Everything | `winget install Git.Git` |
| [GitHub](#github-and-the-github-cli-gh) and `gh` | Hosting the repo, PRs, CI; `gh` reads PRs for cost per PR | Milestone 4 | `winget install GitHub.cli` |
| [uv](#uv) | Installs Python and packages, runs commands | Everything | `winget install astral-sh.uv` |
| [Python](#python) | The language the ledger is written in | Everything | uv |
| [The `ledger` command](#the-ledger-command) | This project's own tool | Everything | `uv sync` |
| [pytest, ruff, mypy, pre-commit](#pytest-ruff-mypy-and-pre-commit) | Tests and code checks | Changing code | `uv sync` |
| [Claude Code](#claude-code) | The thing being measured | Everything | `irm https://claude.ai/install.ps1 \| iex` |
| [OpenTelemetry](#opentelemetry-settings-in-claude-code) | Live metrics, events and traces from Claude Code | Milestone 2 | Built into Claude Code, turned on in settings |
| [Docker Desktop, WSL 2, Compose](#docker-desktop-wsl-2-and-docker-compose) | Runs the Collector and Grafana | Milestones 2, 5 dashboards | `winget install Docker.DockerDesktop` |
| [OpenTelemetry Collector](#opentelemetry-collector) | Receives telemetry, redacts it, writes files | Milestone 2 | Docker image |
| [DuckDB](#duckdb) | The ledger database | Everything | `uv sync` (Python package) |
| [Parquet](#parquet) | Copies of the ledger that Grafana reads | Dashboards | DuckDB writes them |
| [Grafana and the DuckDB plugin](#grafana-and-the-duckdb-plugin) | The dashboards | Dashboards | Docker image |
| [Claude Console and the Admin API](#claude-console-and-the-admin-api) | Company usage and cost | Milestone 5, real org only | Web sign-up |
| [`.env` and pydantic-settings](#env-and-pydantic-settings) | Keeping the Admin key out of git | Milestone 5, real org only | You create the file |
| [YAML config files](#yaml-config-files) | Every setting and threshold | Changing behaviour | In the repo |
| [GitHub Actions and gitleaks](#github-actions-and-gitleaks) | CI checks and secret scanning | Pull requests | GitHub runs them |
| [Windows notifications and Task Scheduler](#windows-notifications-and-task-scheduler) | Budget alerts | Milestone 3, optional | Comes with Windows |
| [VS Code](#vs-code-optional) | Editing code | Optional | `winget install Microsoft.VisualStudioCode` |

---

## PowerShell and the terminal

**What it is.** A text window where you type commands instead of clicking. Windows has two: Command Prompt (old) and
PowerShell (what this project uses). "Terminal" is the app that hosts them.

**Why here.** Every tool in this project is driven by commands, and the commands in the docs are written for
PowerShell.

**Commands you will use.** `cd <folder>` (go into a folder), `pwd` (where am I), `ls` (what is here), `notepad <file>`
(edit a file), the up arrow (repeat the last command), Ctrl+C (stop the running command).

**Traps.**
- A program installed after a window was opened is not found in that window. Close and reopen it.
- `$HOME` means your user folder, `C:\Users\<you>`. `~` works too in most commands.
- Windows PowerShell 5.1 (`powershell.exe`) and PowerShell 7 (`pwsh.exe`) are different programs. Both work for setup;
  budget notifications use 5.1, which every Windows PC has.

## winget

**What it is.** Windows' own package manager: one command installs a program from a trusted catalogue.

**Why here.** It turns "go to five websites, download five installers, click Next many times" into five lines.

**Commands.** `winget install --id <Id> -e`, `winget upgrade --all` (update everything it installed).

**Traps.** If `winget` is not recognized, install or update **App Installer** from the Microsoft Store.

## Git

**What it is.** Version control: it records every change to the code as a commit, so history can be read, compared and
undone. A **repository** (repo) is a folder under Git's control. **Cloning** downloads a repo with its history.

**Why here.** The code lives in a Git repository on GitHub. Git for Windows also installs Git Bash, which Claude Code
uses as its shell on Windows.

**Where configured.** Your name and email: `git config --global user.name` / `user.email`. Line endings:
[`.gitattributes`](../../.gitattributes). What is never committed: [`.gitignore`](../../.gitignore) (`data/`,
`outputs/`, `.env`, `*.local.yaml`). How branches, commits and PRs are done here:
[git-workflow.md](../../.claude/reference/git-workflow.md); a fuller human guide:
[git-guide.md](../../.claude/reference/git-guide.md).

**Commands.** `git clone <url>`, `git pull` (get the latest), `git status` (what changed), `git log --oneline` (history).

**Traps.** Never put a repo in a OneDrive folder. Never commit `.env` or anything in `data/`.

**Docs.** <https://git-scm.com/doc>

## GitHub and the GitHub CLI (gh)

**What it is.** GitHub hosts Git repositories online, with pull requests (a proposed change, reviewed before it is
merged) and Actions (automatic checks). `gh` is GitHub's command-line tool.

**Why here.** Milestone 4 links Claude Code sessions to the pull requests they produced. `uv run ledger load-prs` calls
`gh` to read each PR's state and CI result, using your own login, so no token has to be stored by the project.

**Where configured.** [`src/app/config/prs/fetch.yaml`](../../src/app/config/prs/fetch.yaml).

**Commands.** `gh auth login` (once), `gh auth status` (am I signed in), `gh pr list`.

**Traps.** `load-prs` fails with "could not run gh" until `gh` is installed and signed in. A private repo needs a login
that can see it.

**Docs.** <https://cli.github.com/manual/>

## uv

**What it is.** A fast Python project manager. It installs the right Python version, creates the project's private
environment (`.venv`), installs the exact package versions in [`uv.lock`](../../uv.lock), and runs commands inside that
environment.

**Why here.** One tool replaces installing Python, pip, virtualenv and every package by hand, and gives everyone the
same versions.

**Where configured.** [`pyproject.toml`](../../pyproject.toml) (dependencies, the `ledger` and `mock-admin-api`
commands, tool settings), [`uv.lock`](../../uv.lock) (exact versions), [`.python-version`](../../.python-version)
(Python 3.12).

**Commands.** `uv sync` (install or update everything to match the lock file), `uv run <command>` (run inside the
project's environment), `uv add <package>` (add a dependency).

**Traps.** Always prefix project commands with `uv run`; a bare `ledger` or `pytest` is not found. Run `uv sync` after
every `git pull`.

**Docs.** <https://docs.astral.sh/uv/>

## Python

**What it is.** The programming language the ledger is written in.

**Why here.** Strong data libraries (DuckDB, Pydantic), and it is the language I use daily.

**How it is used.** Code in [`src/app/lib/`](../../src/app/lib/), one folder per area. Data that crosses a boundary is
checked by Pydantic models; values built inside the code are frozen dataclasses. Style rules:
[python-style.md](../../.claude/reference/python-style.md).

**Traps.** You do not install it yourself; uv does. A Python already on the PC is ignored, which is intended.

## The `ledger` command

**What it is.** This project's own command-line tool, defined in [`cli.py`](../../src/app/lib/ledger/cli.py).
`uv run ledger --help` lists every subcommand.

| Command | Does |
|---|---|
| `backfill` | Rebuild the ledger from Claude Code's session logs |
| `report --last 30d` | Cost per project |
| `telemetry-env [--traces]` | Print the settings that turn telemetry on |
| `load-otel` | Rebuild the telemetry tables from the Collector's files |
| `waste --last 7d` | Waste hits from the six rules |
| `weekly` | Write the weekly report to `outputs/weekly/` |
| `alerts` | Check spend limits, notify once per limit passed |
| `load-prs`, `prs --last 30d` | Load PRs with `gh`, then cost per PR |
| `load-admin [--source real]`, `reconcile` | Company usage and cost, compared with local numbers |

`uv run mock-admin-api` starts a fake Admin API with a synthetic company on `127.0.0.1:8765`.

Every loader rebuilds its tables from scratch, so running a command twice is always safe.

## pytest, ruff, mypy and pre-commit

**What they are.** pytest runs the tests in [`tests/`](../../tests/). ruff checks style and formats code (Markdown
code blocks included). mypy checks types. pre-commit runs all of them, plus a secret scan, before each commit.

**Why here.** The same four checks run in CI; running them locally catches problems before a push.

**Commands.**

```powershell
uv run pytest -q
uv run ruff check . ; uv run ruff format --check . ; uv run mypy src
uv run pre-commit install      # optional: run the checks on every commit
```

**Where configured.** `[tool.*]` sections in [`pyproject.toml`](../../pyproject.toml),
[`.pre-commit-config.yaml`](../../.pre-commit-config.yaml).

## Claude Code

**What it is.** Anthropic's coding agent. It reads files, runs commands and edits code in a loop, calling a Claude model
each step. It comes as a command-line tool (`claude`), inside the Claude desktop app, and in editors.

**Why here.** It is what Token Ledger measures. It writes a log of every session to `~/.claude/projects/**/*.jsonl`
(the input for `backfill`) and, once turned on, sends OpenTelemetry (the input for `load-otel`).

**Where configured.** Your user settings: `C:\Users\<you>\.claude\settings.json` (the telemetry `env` block goes
here). This repo's own rules for Claude: [`CLAUDE.md`](../../CLAUDE.md) and
[`.claude/settings.json`](../../.claude/settings.json) (permissions and hooks).

**Signing in.** Three separate ways, and they do not share a login:

| Where | How to sign in | Notes |
|---|---|---|
| Desktop app | In the app | Its built-in `claude.exe` lives deep under `AppData\Local` and is not on your PATH |
| Terminal (`claude`) | `claude auth login` (browser) | Stored in `C:\Users\<you>\.claude\.credentials.json`. Can expire |
| Terminal, long-lived | `claude setup-token`, then set the user environment variable `CLAUDE_CODE_OAUTH_TOKEN` | For scripts and when the browser login keeps expiring. Treat it like a password |

**Commands.** `claude` (interactive), `claude -p "<prompt>"` (one prompt, print the answer, exit), `claude --version`,
`claude auth login`, `/login` and `/model` inside a session.

**Traps.**
- Signing in to the desktop app does not sign in the terminal.
- After installing, `claude` is only found in new terminal windows. If still not found, add `C:\Users\<you>\.local\bin`
  to your user PATH (see the quick start's Troubleshooting).
- Settings are read when a session starts; change them, then start a new session.
- The cost the ledger shows is API list price. On a subscription it is not what you pay.

**Docs.** <https://code.claude.com/docs/en/setup>, <https://code.claude.com/docs/en/authentication>

## OpenTelemetry settings in Claude Code

**What it is.** OpenTelemetry (OTel) is the open standard for sending metrics, events (logs) and traces out of software.
Claude Code supports it natively; it is off until environment variables turn it on.

**Why here.** Live data that the session logs lack: Claude Code's own cost estimate, latency, tool success, errors,
and the timing of each step.

**Where configured.** `uv run ledger telemetry-env --traces` prints the block, from
[`src/app/config/telemetry/env.yaml`](../../src/app/config/telemetry/env.yaml). It goes in the `env` block of your
**user** settings file; a repo's settings cannot turn telemetry on or redirect it.

| Variable | Meaning |
|---|---|
| `CLAUDE_CODE_ENABLE_TELEMETRY=1` | Master switch |
| `OTEL_METRICS_EXPORTER=otlp`, `OTEL_LOGS_EXPORTER=otlp` | Send metrics and events over OTLP |
| `OTEL_EXPORTER_OTLP_PROTOCOL=grpc`, `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4317` | To the local Collector |
| `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta` | Each metric point is an increase, so they can be summed |
| `OTEL_METRICS_INCLUDE_REPOSITORY`, `OTEL_METRICS_INCLUDE_VERSION` | Add repo and version to records |
| `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1`, `OTEL_TRACES_EXPORTER=otlp` | Traces (beta), added by `--traces` |

**Traps.** Never set `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS`,
`OTEL_LOG_TOOL_CONTENT`, `OTEL_LOG_RAW_API_BODIES` or `ENABLE_BETA_TRACING_DETAILED`: they put your prompts and code
into the telemetry. Use `127.0.0.1`, not `localhost` (which can resolve to IPv6, which the Collector is not published
on). Metrics are sent once a minute, so wait about 70 seconds before loading.

**Learn more.** [OpenTelemetry lesson](../learn/03-opentelemetry.md), [milestone 2 lesson](../learn/m2-live-telemetry.md),
<https://code.claude.com/docs/en/monitoring-usage>.

## Docker Desktop, WSL 2 and Docker Compose

**What they are.** Docker runs programs in **containers**: isolated, pre-packaged Linux environments built from an
**image**. Docker Desktop is the Windows app that runs Docker, using **WSL 2** (a small Linux virtual machine inside
Windows). **Docker Compose** starts several containers together from one file.

**Why here.** The Collector and Grafana are Linux server programs. Docker runs exactly the pinned versions, with no
install on Windows itself, and `docker compose down` removes them cleanly.

**Where configured.** [`compose.yaml`](../../compose.yaml): two services, `otel-collector` (pinned
`otel/opentelemetry-collector-contrib:0.166.0`) and `grafana` (`grafana/grafana:13.4.0-ubuntu`). Ports are published
on `127.0.0.1` only, so nothing outside the PC can reach them. Folders from the repo are mounted into the containers.

**Commands.** `docker compose up -d` (start in the background), `docker compose ps` (status), `docker compose logs
<service>` (what went wrong), `docker compose down` (stop and remove the containers; data in `data/` stays),
`docker compose up -d --force-recreate otel-collector` (restart after a config change), `docker info` (is the engine
running).

**Traps.**
- Docker Desktop must be running (**Engine running**) before any `docker` command works.
- If Docker Desktop crashes right after starting, a stale socket file from an earlier run is a known cause: rename
  `%LOCALAPPDATA%\docker-secrets-engine` and start it again.
- If a mounted folder does not exist, Docker creates it, and the ledger may then be unable to write there. Run a load
  before the first `docker compose up`.
- Docker Desktop is free for personal use and small businesses; larger companies need a paid plan.

**Docs.** <https://docs.docker.com/desktop/setup/install/windows-install/>

## OpenTelemetry Collector

**What it is.** A standalone program that receives telemetry, processes it, and sends it on. Its config is a set of
pipelines: receivers, then processors, then exporters.

**Why here.** It speaks OTLP for us, deletes anything that could hold my prompts, code or identity before it touches
disk, and writes plain JSON lines files that the loader reads.

**Where configured.** [`collector/otel-collector.yaml`](../../collector/otel-collector.yaml). Output:
`data/raw/otel/metrics.jsonl`, `logs.jsonl`, `traces.jsonl`.

**Traps.** After editing its config, recreate the container. The output files only grow; `load-otel` rereads them all
each run, which is fine for months of use.

**Learn more.** [Milestone 2 lesson](../learn/m2-live-telemetry.md), <https://opentelemetry.io/docs/collector/>.

## DuckDB

**What it is.** An analytics database that lives in a single file and runs inside the Python process. No server, no
password.

**Why here.** All the questions are "sum cost by something over millions of rows", which DuckDB answers in
milliseconds. The ledger is `data/processed/ledger.duckdb`.

**Commands.** Open it from Python to look around:

```powershell
uv run python -c "import duckdb; duckdb.connect('data/processed/ledger.duckdb', read_only=True).sql('SHOW TABLES').show()"
```

**Traps.** Only one program may write to the file at a time. Close any Python window holding it open before a load.

**Learn more.** [DuckDB lesson](../learn/02-duckdb.md), <https://duckdb.org/docs/>.

## Parquet

**What it is.** A compressed, column-oriented file format for tables.

**Why here.** After every load, the dashboard's tables are copied to `data/processed/dashboard/*.parquet`. Grafana reads
those, so it never locks the ledger file the loaders write to.

## Grafana and the DuckDB plugin

**What it is.** Grafana is a dashboard web app. It stores no data; each panel runs a query when it loads. The
MotherDuck DuckDB plugin lets it query Parquet files with DuckDB SQL.

**Why here.** Charts over time, per project and per model, viewable in the browser at <http://127.0.0.1:3000>.

**Where configured.** [`grafana/provisioning/`](../../grafana/provisioning/) (the data source and where dashboards come
from) and [`grafana/dashboards/`](../../grafana/dashboards/) (one JSON file per dashboard: "Token Ledger" and "Token
Ledger: company view"). They are loaded read-only at start, so changes are made in these files, not in the browser.

**Traps.**
- First login is `admin` / `admin`; change the password when asked.
- The plugin is not signed by Grafana, so `compose.yaml` allows it by name. The image is the Ubuntu one because the
  plugin needs it.
- Empty panels usually mean nothing is loaded yet, or the time picker (top right) is too narrow.

**Docs.** <https://grafana.com/docs/grafana/latest/>

## Claude Console and the Admin API

**What they are.** The Claude Console (<https://platform.claude.com>) is where API usage is billed, under an
**organization**. The Admin API lets an organization admin read usage and cost by model, workspace, API key and person.

**Why here.** Milestone 5 shows the company view of AI spend: per team, per user, against budget, and reconciled with
local numbers. Claude Code on a claude.ai subscription never shows in a Console org, so the project ships a mock
(`uv run mock-admin-api`) with a synthetic company, and the real API is optional.

**Getting a key.** Admin keys start with `sk-ant-admin` and only an organization admin can create one, in the Console
under **Settings**, **Admin keys**.

**Traps.** Usage data can take up to 24 hours to appear. Amounts come in cents. Keep spend at $0 by not buying credits
and leaving auto-reload off.

**Learn more.** [Milestone 5 lesson](../learn/m5-company-view.md).

## `.env` and pydantic-settings

**What it is.** `.env` is a plain text file of `NAME=value` lines in the repo folder. pydantic-settings reads it (or
real environment variables) into the program and treats the value as a secret that is never printed.

**Why here.** The real Admin key must reach the program without ever being committed. `.env` is in
[`.gitignore`](../../.gitignore).

**Contents.** One line: `ANTHROPIC_ADMIN_KEY=sk-ant-admin...`

**Traps.** Notepad may save it as `.env.txt`; check with `Get-ChildItem -Force .env*`. Never paste the key into a chat,
an issue or a screenshot. If it ever leaks, delete it in the Console and create a new one.

## YAML config files

**What they are.** Human-readable settings files. Each Python module has one at the mirrored path under
[`src/app/config/`](../../src/app/config/): `lib/ledger/prices.py` reads `config/ledger/prices.yaml`.

**Why here.** Prices, thresholds, file locations and waste rules change without touching code. A typo in a key fails at
start instead of being silently ignored.

**Personal overrides.** Budget amounts go in `src/app/config/ledger/budget.local.yaml`, which is read instead of
`budget.yaml` when it exists. Every `*.local.yaml` is git-ignored, so personal values are never committed.

## GitHub Actions and gitleaks

**What they are.** GitHub Actions runs [`ci.yml`](../../.github/workflows/ci.yml) on every push and pull request: ruff,
mypy, the tests a change needs, and gitleaks, which scans the whole history for anything that looks like a secret.

**Why here.** Nothing broken or secret reaches `main`. You do not run Actions yourself; check a PR's checks on GitHub.

## Windows notifications and Task Scheduler

**What they are.** `ledger alerts` shows a Windows notification (a "toast") when spend passes a limit, through Windows
PowerShell. Task Scheduler is Windows' built-in way to run a command on a timer.

**Why here.** To get budget alerts without remembering to check, schedule `uv run ledger backfill` followed by
`uv run ledger alerts` every hour (Task Scheduler, **Create Basic Task**, action "Start a program": `powershell.exe`,
arguments `-NoProfile -Command "cd C:\dev\token-ledger; uv run ledger backfill; uv run ledger alerts"`).

**Traps.** Limits are off until set in `budget.local.yaml`. Each limit notifies once per period.

## VS Code (optional)

**What it is.** A free code editor.

**Why here.** The repo ships [`.vscode/settings.json`](../../.vscode/settings.json): it picks the project's Python,
formats on save with ruff, and uses Git Bash as the terminal. Open the folder with `code .` from the repo.

**Install.** `winget install --id Microsoft.VisualStudioCode -e`, then install the **Python** and **Ruff** extensions
when VS Code suggests them.
