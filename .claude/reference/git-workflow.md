# Git workflow

How branches, commits and pull requests are made in this repo, by a human or an agent. It is my standard git workflow
from my other projects.

Two neighbouring files. [agent-guardrails.md](agent-guardrails.md) is what an agent may run without asking and what it
may not run at all, with the reasoning behind each verdict. [git-guide.md](git-guide.md) is the human-facing reference:
the daily loop, resolving a rebase conflict, sizing a branch, machine setup, and getting lost work back.

The guardrails do not forbid the workflow below. Plain `git push --force`, `-f`, `--mirror` and `git filter-branch` are
denied, because they rewrite history other people may share. `git push` asks first, `--force-with-lease` included: that
is the normal last step of catching up your own branch, and it is meant to be approved.

## Branches

Trunk-based development: every change goes on a short branch from an up-to-date `main` and lands through a pull request.
One branch per task.

- **Names:** `category/description-with-dashes`, lower case, no underscores or spaces. Categories: `feature/`, `bug/`,
  `docs/`, `hotfix/`, and `release/` if one is ever needed. Pick the category from what the change does: a new module is
  `feature/`, a wrong result is `bug/`, a README fix is `docs/`.
- **Size:** one atomic piece of work. `docs/fix-typo` is too small (fix it on the branch it belongs to). A branch whose
  description needs "and" is probably two.
- **Catching up:** rebase your branch onto `main` (`git pull --rebase origin main`), then `git push
  --force-with-lease`. Never merge `main` into a feature branch: it leaves a merge commit inside the branch, so the
  branch no longer reads as a clean sequence of decisions. The one exception is a branch someone else has built on,
  which was never yours to rebase.
- **Direction:** rebase out of `main`, merge into `main`. Never rebase `main` itself.
- **No stacked pull requests:** base every pull request on `main`. A pull request based on another branch is merged into
  that branch, not `main`, unless its base branch is deleted first.
- **Short work needs no branch.** A single session that ends in one commit on `main` is fine when nobody else is working
  here and nothing is deployed from it. Say so rather than opening a pull request to yourself.

## Commit messages

```text
tag(scope): Header

Body

Footer
```

- **Header:** imperative mood, at most 50 characters, for example `feat(intake): Read the mixed date formats`.
- **Tags:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`. The scope is the part of
  the repo it touches: the area folder under `lib/` once there is one, plus `claude`, `ci`, `deps`, `docs`, `readme`,
  `notes` and `repo`.
- **Body:** what changed and why, not how. Name the design choices and their reasons, with numbers where there are any.
  Lines of at most 72 characters.
- **Footer:** issue references and breaking changes.
- **One working step per commit.** Each commit leaves ruff, mypy and pytest passing. If the header needs "and", it is
  probably two commits.
- **Author:** `Anders Henriksen <anhenr.dev@gmail.com>`. Never override the author.
- **Attribution:** I am the only author. No co-author trailers for tools or assistants, and no generated-by lines in
  pull requests (see [CLAUDE.md](../../CLAUDE.md)).

## Pull requests

- Open from the branch into `main` with `gh pr create`. The title is the commit header; GitHub uses it as the header of
  the squash commit.
- The body has a `## Summary` (what changed and why) and a `## Test plan` (what was run and what it showed, with
  numbers).
- CI must be green: lint, types, the tests the commit needs and the secret scan.
- I review and squash-merge; the branch is deleted on merge. An agent opens a pull request when the task asks for one,
  and merges only when I say so.

## What never gets committed

- Input material and anything derived from it: `data/` and `outputs/` are git-ignored, so a result has to be
  reproducible from the input and the code rather than stored.
- Secrets. `.env` is git-ignored and never read. If one is ever committed, the secret scan fails the push, and the
  answer is to rotate the key, not to rewrite history.

The [commit-push-pr](../commands/commit-push-pr.md) command runs the whole sequence.
