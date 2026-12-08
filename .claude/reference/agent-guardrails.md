# Agent guardrails

What a Claude Code agent in this repo may do, how that is enforced, and where the enforcement stops. Tracked in git,
so a repo started from this template carries the same rules from its first commit.

Two boundaries:

1. **Publishing or destroying history needs a human.** The everyday loop stays silent.
2. **The input is read-only.** `data/raw/` is what arrived; nothing an agent runs may change it.

> **Changes here take effect in a new session.** Claude Code reads `.claude/settings.json` at startup. After editing it,
> restart Claude Code.

## Why this is needed at all

The everyday loop runs with few prompts, by design. In auto mode a classifier replaces most of them, and read-only git
is unprompted in every mode. That is the right trade for `git status` and `uv run pytest`. It is the wrong trade for a
push, because publishing and rewriting history would then happen with no checkpoint.

"It is in git, so it is safe" is only true for work that was **committed**. `git clean -fdx`, `git reset --hard` and
`git checkout -- .` destroy uncommitted and untracked files, and there is no reflog for a file that was never
committed. The same goes for `data/raw/`: it is git-ignored, so git will not bring it back either.

## How it is enforced

Three layers, strongest first. Each covers a gap in the others.

| Layer | Where | Strength |
|---|---|---|
| `permissions.deny` | [settings.json](../settings.json) | Absolute. Evaluated before the auto-mode classifier and cannot be overridden by an allow rule, by the classifier, or by asking Claude nicely. No prompt: the action cannot happen. |
| `permissions.ask` | [settings.json](../settings.json) | Forces a prompt in **every** mode, auto and `bypassPermissions` included. Cannot be auto-approved. Matches literal command text, so an unusual spelling slips past it. |
| [CLAUDE.md](../../CLAUDE.md) | repo root | Advisory, and not useless: the auto-mode classifier reads it, so a rule stated there steers both the model and the classifier. |

Rules are evaluated deny, then ask, then allow, and the first match wins. Specificity does not change that order, so a
narrow allow rule never beats a broad deny.

Permission rules are enforced by Claude Code itself, not by the model, which is what makes them worth writing. What
they are not is OS-level isolation. That comes from the sandbox, and on this machine there is none: the sandbox runs on
macOS, Linux and WSL2, and on native Windows Claude Code runs commands unsandboxed. Running Claude Code inside WSL2
would get the sandbox back. On native Windows these three layers are the whole toolkit, with `PreToolUse` hooks as the
one thing underneath them that sees a full command before it runs.

## What is allowed, asked and denied here

Everything below is in [settings.json](../settings.json), written twice, once for `Bash` and once for `PowerShell`.

| Verdict | Commands |
|---|---|
| **Allowed, no prompt** | `uv sync`, `uv add`, `uv lock`, `uv run` with pytest, ruff, mypy, python or pre-commit, and the everyday git loop: `status`, `diff`, `log`, `add`, `commit`, `branch`, `switch`, `stash push`, `stash list` |
| **Prompts you** | `git push` in any form, `--force-with-lease` included; `gh pr` and `gh repo` in any form; and everything that throws away work git cannot give back: `reset --hard`, `reset --merge`, `reset --keep`, `restore`, `checkout`, `clean`, `branch -D`, `stash drop`, `stash clear`, `commit --amend` |
| **Denied outright** | `git push --force`, `push -f`, `push --mirror`, `git filter-branch`, `git clean -fdx`, reading `.env` or any `.env.*` file anywhere in the repo, and editing anything under `data/raw/`, through the file tools or the obvious shell spellings ([guard_raw_data.py](../hooks/guard_raw_data.py)) |

Five deliberate choices:

- **Every push prompts, rather than only the dangerous ones.** A solo repo has no shared feature branches to protect,
  so the interesting checkpoint is not "which branch" but "this is leaving the machine". One prompt per push is cheap
  and it is the last place to notice that `data/` or a key is in the commit.
- **`--force-with-lease` prompts; plain `--force` is denied.** The lease refuses to overwrite work your local ref does
  not already know about, so it is the safe force and the normal last step after a rebase. Denying it outright would
  only push you towards plain `--force`. Note the lease is weaker than it looks: it compares against your
  remote-tracking ref, and `git fetch` runs with no prompt, so a fetch since you last looked silently refreshes the
  very thing it checks.
- **Rebasing your own branch is normal, not an exception to argue for.** Everything denied above rewrites history
  someone else may share. `git pull --rebase origin main` runs with no prompt, and the `push --force-with-lease` after
  it prompts once. Merging `main` into the branch to dodge that prompt is worse, not safer: see
  [git-guide.md](git-guide.md).
- **Anything that destroys uncommitted work prompts, including `git restore`.** `restore`, `reset --hard`,
  `checkout -- .` and `clean` are all one keystroke from deleting work that was never committed, and there is no reflog
  for that. `git switch` and `git stash push` are allowed, because they are the versions that keep your work.
- **`git clean -fd` prompts, `-fdx` is denied.** `-x` also removes ignored files, which here means `data/` and
  `outputs/`: the input somebody sent you, and every result derived from it. Deny is evaluated before ask, so the
  `-fdx` spelling stays blocked even though `clean` is on the ask list.

## Two rules when you edit the rules

Both of these fail silently, so they are worth knowing before touching [settings.json](../settings.json):

- **Write path rules as `Edit(...)`, never `Write(...)` or `NotebookEdit(...)`.** Claude Code checks file permissions
  against `Edit(path)` and `Read(path)` rules only. A path rule under another tool name is accepted, never consulted,
  and warns at startup. `Edit` already covers every built-in tool that edits files. A `Read` deny also blocks editing
  and writing the same path, including creating a file there.
- **Write shell rules twice, once as `Bash(...)` and once as `PowerShell(...)`.** They are separate tools with separate
  rule namespaces, and PowerShell is the primary shell in the desktop app on Windows. A rule in one namespace does
  nothing for the other. PowerShell canonicalizes common aliases, so a rule naming the cmdlet also catches its
  aliases, and matching is case-insensitive.

## What is not protected

- **A subprocess that opens files itself is invisible** to the file-tool checks. A script that reads `data/raw/` and
  rewrites it in place is a script, not an `Edit` call. [guard_raw_data.py](../hooks/guard_raw_data.py) catches `rm`,
  `mv`, `sed -i`, a redirect, `Remove-Item`, `Set-Content` and the like when the command names `data/raw/`, and nothing
  that hides the path inside a script or a variable.
- **A shell rule matches command text, not a program.** `Bash(git push --force *)` does not match the same thing
  invoked another way, so these rules are a checkpoint on the obvious spelling, not a wall around the binary.
- **Nothing here restricts a human at a terminal.** These are agent guardrails only.
- **Attribution is advisory.** That an agent never credits itself is enforced by [CLAUDE.md](../../CLAUDE.md) and
  [git-workflow.md](git-workflow.md), not by any check. Read a commit message and a pull request body before they go
  out.

## Changing or testing the rules

Rules live in [settings.json](../settings.json) under `permissions`. A denial prints a `permissionDecision` JSON
object; silence means allow. Personal additions that should not be shared go in `.claude/settings.local.json`, which is
git-ignored; anything that should apply to anyone working here, a hook above all, goes in the tracked file.

After changing anything, restart Claude Code and check the merged rule set is what you expect.
