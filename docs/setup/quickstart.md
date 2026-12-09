# Quick start: from a blank Windows PC to a working Token Ledger

This guide assumes nothing. If you have never opened a terminal, installed a developer tool or used Git, follow it top
to bottom and you will end with the ledger built from your own Claude Code history, live telemetry flowing, and the
dashboards open in your browser.

What each tool is and why the project uses it is in [tools.md](tools.md). This page only says what to do.

**Time:** about 60 to 90 minutes, most of it waiting for downloads and one restart.
**Cost:** $0 for the tools, which are all free for personal use. Claude Code itself needs a paid Claude plan (below).

## What you need before you start

- A Windows 10 (version 21H2 or later) or Windows 11 PC, 64-bit, that you can install programs on as an administrator.
- About 15 GB of free disk space (Docker and its images take most of it).
- A Claude account with a Pro, Max, Team or Enterprise plan, which Claude Code needs.
- A GitHub account. Only needed from part 6 on (cost per PR); the rest works without one.
- An internet connection.

## How to read the commands

Every grey box is a command to type, or paste, into **PowerShell**, then press Enter. Lines that start with `#` are
comments: you can paste them too, PowerShell ignores them. When a box says `<something>`, replace the whole thing,
angle brackets included, with your own value.

When a step says **"close and reopen PowerShell"**, do it. A newly installed program is only found by windows opened
after the install.

## Part 1: open PowerShell and check winget

1. Press the Windows key, type `PowerShell`, and click **Windows PowerShell** (or **Terminal**, which opens
   PowerShell). A window opens with a line such as `PS C:\Users\yourname>` and a blinking cursor after it. That is the terminal.
2. Check that winget, Windows' own package installer, is there:

   ```powershell
   winget --version
   ```

   You should see a version such as `v1.12.x`. If PowerShell says `winget` is not recognized, open the **Microsoft
   Store**, search for **App Installer**, install or update it, then close and reopen PowerShell.

## Part 2: install Git and uv

1. Install Git (version control, and the Bash shell Claude Code prefers on Windows):

   ```powershell
   winget install --id Git.Git -e --source winget --accept-source-agreements --accept-package-agreements
   ```

2. Install uv (it installs Python and every Python package this project needs):

   ```powershell
   winget install --id astral-sh.uv -e --source winget --accept-source-agreements --accept-package-agreements
   ```

   Answer **Yes** to any Windows "allow this app to make changes" prompt.

3. **Close and reopen PowerShell**, then check both:

   ```powershell
   git --version
   uv --version
   ```

   Each prints a version number. You do not need to install Python yourself: uv downloads the right version (3.12,
   pinned in the repo's `.python-version`) the first time it needs it.

4. Tell Git who you are. This name and email go on every commit you make:

   ```powershell
   git config --global user.name "<Your Name>"
   git config --global user.email "<you@example.com>"
   ```

## Part 3: get the code

1. Pick a folder for code. **Its path must not contain `OneDrive`**: OneDrive syncs every file as it changes, which
   makes Git, uv and the database very slow and can corrupt files. A folder such as `C:\Users\<you>\Desktop\programming`
   is fine if your Desktop is not synced; `C:\dev` always is.

   ```powershell
   mkdir C:\dev -Force
   cd C:\dev
   ```

   (Use your own folder instead of `C:\dev` if you prefer. Check with `pwd` that the path has no `OneDrive` in it.)

2. Download the repository and step into it:

   ```powershell
   git clone https://github.com/AndersHenriksen-dev/token-ledger.git
   cd token-ledger
   ```

3. Install Python and the project's packages, then run the tests:

   ```powershell
   uv sync
   uv run pytest -q
   ```

   `uv sync` takes a minute the first time. The tests should end with a line like `368 passed in 13s` (the number grows
   as the project does). If anything says `failed`, stop and see [Troubleshooting](#troubleshooting).

From here on, **every command runs inside the `token-ledger` folder**. If you open a new PowerShell window, go back
there first with `cd C:\dev\token-ledger`.

## Part 4: install and sign in to Claude Code in the terminal

The ledger reads the session logs that Claude Code writes, so Claude Code must be installed and used at least once.

> **The desktop app is not enough.** The Claude desktop app has Claude Code built in, but its copy is not on your
> PATH (typing `claude` in PowerShell will not find it), and signing in to the app does **not** sign in the terminal.
> Install the command-line version as well, and sign it in separately.

1. Install Claude Code for the terminal:

   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```

   It shows no progress while downloading; wait for the prompt to come back.

2. **Close and reopen PowerShell**, go back to the repo, and check:

   ```powershell
   cd C:\dev\token-ledger
   claude --version
   ```

   If it says `claude` is not recognized, see [Troubleshooting](#troubleshooting).

3. Sign in. This opens your browser; approve the login there, then come back:

   ```powershell
   claude auth login
   ```

4. Run one short session so there is something to measure:

   ```powershell
   claude -p "Read README.md and tell me in one sentence what this repo does."
   ```

   It should print one sentence. Claude Code has now written its first transcript under
   `C:\Users\<you>\.claude\projects\`.

**Optional, so the terminal login does not expire:** run `claude setup-token`, approve in the browser, and copy the
long token it prints. Save it as a user environment variable with the two lines below. The first asks for the token
and hides it, so it never lands in PowerShell's command history; paste it there and press Enter. Never paste the token
into a chat, a file in the repo or a screenshot.

```powershell
$token = Read-Host 'Paste the token' -AsSecureString
[Environment]::SetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN', [Net.NetworkCredential]::new('', $token).Password, 'User')
```

Close and reopen PowerShell for it to take effect. While this variable is set, Claude Code uses it instead of the
browser login.

## Part 5: first result, cost from your history

```powershell
uv run ledger backfill
uv run ledger report --last 30d
```

`backfill` prints how many files, lines, API calls and sessions it read. `report` prints a table of cost per project
over the last 30 days, at API list price (what the work would cost on the API, not what your subscription charges).

You now have `data\processed\ledger.duckdb`, the ledger. Everything after this adds to it.

## Part 6: GitHub CLI, for cost per pull request (optional)

Only useful if you open pull requests on GitHub from your Claude Code sessions.

1. Install and sign in:

   ```powershell
   winget install --id GitHub.cli -e --source winget --accept-source-agreements --accept-package-agreements
   ```

   **Close and reopen PowerShell**, `cd` back to the repo, then:

   ```powershell
   gh auth login
   ```

   Answer: **GitHub.com**, **HTTPS**, **Yes** (authenticate Git with your GitHub credentials), **Login with a web
   browser**. Copy the one-time code it shows, press Enter, paste the code in the browser and approve.

2. Check, then load your PRs:

   ```powershell
   gh auth status
   uv run ledger load-prs
   uv run ledger prs --last 30d
   ```

## Part 7: Docker Desktop (needed for live telemetry and the dashboards)

Skip Parts 7 to 9 if the `report` table from Part 5 is all you want.

Docker runs the OpenTelemetry Collector and Grafana for you, each in its own container, without installing them on
Windows directly.

1. Docker needs WSL 2 (Windows Subsystem for Linux). Open PowerShell **as administrator** (right-click Windows
   PowerShell, **Run as administrator**) and run:

   ```powershell
   wsl --install --no-distribution
   ```

   **Restart the PC** when it finishes, even if it does not ask. If it says WSL is already installed, carry on.

2. Install Docker Desktop (in a normal PowerShell window):

   ```powershell
   winget install --id Docker.DockerDesktop -e --source winget --accept-source-agreements --accept-package-agreements
   ```

3. Start **Docker Desktop** from the Start menu. Accept the agreement. You can skip signing in ("Continue without
   signing in") and skip the survey. Wait until the bottom-left corner says **Engine running** (green). The first
   start can take a few minutes.

4. Check from PowerShell (reopen it first):

   ```powershell
   docker info
   docker compose version
   ```

   `docker info` prints a long list with `Server Version`. If it says it cannot connect to the Docker engine, Docker
   Desktop is not running yet, or see [Troubleshooting](#troubleshooting).

## Part 8: start the Collector and Grafana

1. Open a normal (not administrator) PowerShell window and go to the repo with `cd C:\dev\token-ledger`. Make sure
   Part 5 has run at least once (it creates `data\processed\dashboard\`, which Grafana reads; if Docker
   creates that folder first, the ledger cannot write to it). Then:

   ```powershell
   docker compose up -d
   docker compose ps
   ```

   The first run downloads two images and Grafana's DuckDB plugin, about 1 GB, so give it a few minutes. `ps` should
   list `otel-collector` and `grafana`, both `running` (or `Up`), with ports on `127.0.0.1` only.

2. Open <http://127.0.0.1:3000> in your browser. Sign in with user `admin`, password `admin`. Grafana then asks for
   a new password: set one. The "Token Ledger" dashboard opens; the History row shows your backfill.

Docker Desktop restarts both containers on its own whenever it starts, so this is a one-time step.

## Part 9: turn on live telemetry

Claude Code only sends telemetry when your **user** settings tell it to. This step changes one file:
`C:\Users\<you>\.claude\settings.json`.

1. Print the settings block the project needs:

   ```powershell
   uv run ledger telemetry-env --traces
   ```

   It prints a JSON block that starts with `{ "env": {` and a line listing flags that must stay unset.

2. Back up your settings file, then open it in Notepad:

   ```powershell
   if (-not (Test-Path $HOME\.claude\settings.json)) { Set-Content $HOME\.claude\settings.json '{}' }
   Copy-Item $HOME\.claude\settings.json $HOME\.claude\settings.json.bak
   notepad $HOME\.claude\settings.json
   ```

3. Merge the printed keys into the file's `"env"` block:
   - If the file is just `{}`, replace it with the whole printed block.
   - If it already has an `"env": { ... }` block, copy each printed `"KEY": "value"` line into it, with a comma between
     entries.
   - If it has other settings but no `"env"`, add the `"env": { ... }` block after the first `{`, followed by a comma.

   Save and close Notepad. Then check the file is still valid JSON (no output means it is fine; a red error means a
   comma or brace is wrong, so open it again or restore `settings.json.bak`):

   ```powershell
   Get-Content $HOME\.claude\settings.json -Raw | ConvertFrom-Json | Out-Null
   ```

   Never add any of the flags on the command's "Keep these unset" line: they would send your prompts and code into the
   telemetry.

4. Claude Code reads these settings when it starts, so run a fresh session:

   ```powershell
   claude -p "List the files in this folder and say which one is the README."
   ```

5. Wait about 70 seconds (metrics are sent once a minute), then load what arrived:

   ```powershell
   uv run ledger load-otel
   ```

   It should report some metric points, events and spans, and no "Dropped ... content" warning. Reload the Grafana
   dashboard: the Live row now has data.

## Part 10: the rest of the commands

All optional, all safe to run any time:

```powershell
uv run ledger waste --last 7d      # wasted work from the six rules, most expensive first
uv run ledger weekly               # last week's report, written to outputs\weekly\
uv run ledger alerts               # check spend limits (off until you set them, see below)
```

**Spend limits:** copy the template and set your own amounts in USD per day and week:

```powershell
Copy-Item src\app\config\ledger\budget.yaml src\app\config\ledger\budget.local.yaml
notepad src\app\config\ledger\budget.local.yaml
```

Change `daily_usd: null` and `weekly_usd: null` to numbers, such as `daily_usd: 20`. The `.local.yaml` file is never
committed.

**Company view on synthetic data:** open a second PowerShell window in the repo and run `uv run mock-admin-api`
(leave it running). In the first window run `uv run ledger load-admin`. Grafana's "Token Ledger: company view"
dashboard shows a made-up company's spend. Stop the mock with Ctrl+C.

## Part 11: the real Admin API (optional, advanced)

Only if you have, or want, a Claude Console organization with some API spend. Your Claude Code use on a subscription
never shows there.

1. Sign in at <https://platform.claude.com>. Admin keys need an **organization** and the **admin** role in it.
   Under **Settings**, open **Admin keys** and create one. It starts with `sk-ant-admin`. Copy it.
2. Create a file named `.env` in the repo folder, holding the key:

   ```powershell
   notepad .env
   ```

   Notepad asks whether to create the file: **Yes**. Type one line, `ANTHROPIC_ADMIN_KEY=<your-admin-key>`, then
   **File, Save as**, set **Save as type** to **All files**, check the name is exactly `.env`, and save. (Plain Save
   can add `.txt`; the last Troubleshooting row fixes that.) `.env` is git-ignored, so it is never committed. Do not show it to anyone or paste it into a chat.
3. Load the real organization's data:

   ```powershell
   uv run ledger load-admin --source real --since 2026-12-01
   ```

**Keep this at $0:** in the Console, do not buy credits and turn auto-reload off, so spending stops when any included
credits run out.

## Everyday use

```powershell
cd C:\dev\token-ledger
git pull                       # get the latest code
uv sync                        # install anything new it needs
uv run ledger backfill         # refresh history
uv run ledger load-otel        # refresh live telemetry
docker compose up -d --force-recreate   # apply updates to the Collector and Grafana; data is kept
```

Then open <http://127.0.0.1:3000>. To stop the containers: `docker compose down` (your data stays in `data\`). To
start them again: `docker compose up -d`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `<tool> is not recognized as the name of a cmdlet` right after installing | This PowerShell window was opened before the install | Close and reopen PowerShell |
| `claude` is not recognized after the installer ran and PowerShell was reopened | Its folder, `C:\Users\<you>\.local\bin`, is not on your PATH | Run `[Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ";$HOME\.local\bin", 'User')`, then reopen PowerShell |
| `claude` says you are not logged in, although the desktop app is | The terminal has its own login | `claude auth login`, or set `CLAUDE_CODE_OAUTH_TOKEN` (Part 4) |
| `irm is not recognized` | You are in Command Prompt, not PowerShell | Open Windows PowerShell instead |
| `uv sync` or Git is extremely slow, or files go missing | The repo is inside a OneDrive folder | Clone again into a folder whose path has no `OneDrive` |
| `No transcript folder at ...` from `backfill` | Claude Code has never run in the terminal on this PC | Do Part 4, step 4 |
| `docker` says it cannot connect to the engine | Docker Desktop is not started, or still starting | Start Docker Desktop and wait for **Engine running** |
| Docker Desktop closes or crashes right after starting | A leftover socket file from an earlier Docker run (`%LOCALAPPDATA%\docker-secrets-engine\engine.sock`) | Quit Docker Desktop, rename the folder `%LOCALAPPDATA%\docker-secrets-engine` to `docker-secrets-engine.old`, start Docker Desktop again. Delete the `.old` folder once Docker works |
| Docker says WSL is missing or virtualization is disabled | WSL 2 or CPU virtualization is off | Run Part 7 step 1 again; if it still fails, turn on virtualization (Intel VT-x or AMD-V) in the PC's BIOS settings |
| Grafana at 127.0.0.1:3000 does not load | Containers not running, or still downloading the plugin | `docker compose ps`; `docker compose logs grafana` shows why |
| Grafana panels are empty | Nothing loaded yet, or the time range is too short | Run `backfill` and `load-otel`, then set the time picker (top right) to "Last 30 days" |
| `load-otel` says `No telemetry folder` | The Collector has not received anything yet | Check `docker compose ps`, Part 9 settings, and that a Claude Code session ran after the change |
| Live panels stay empty after a session | Claude Code was started before the settings change, or under 60 seconds passed | Start a new session, wait 70 seconds, `load-otel` again |
| `Could not set lock on file ... ledger.duckdb` | Another program has the ledger open for writing (often a Python window left open) | Close it and rerun |
| `Dashboard files not refreshed ... Rerun once Grafana is idle` | Grafana was reading a file while the load replaced it | Run the same load again a minute later |
| `could not run gh` from `load-prs` | GitHub CLI missing or not signed in | Part 6 |
| `Set ANTHROPIC_ADMIN_KEY in .env` | `.env` missing, misspelled, or saved as `.env.txt` | In the repo folder run `Get-ChildItem -Force .env*`; rename `.env.txt` to `.env` with `Rename-Item .env.txt .env` |

If something else fails, read the last 5 lines of the error: they usually name the file or command at fault.
