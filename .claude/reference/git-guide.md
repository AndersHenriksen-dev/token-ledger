# Git guide

The working reference for using git in this repo day to day: the daily loop, resolving a rebase conflict, sizing a
branch, the machine setup worth doing once, and how to get work back when something goes wrong.

Two neighbouring files, so nothing is written twice:

- [git-workflow.md](git-workflow.md) is the convention an agent must match when it authors a branch, a commit or a pull
  request. Read that one before committing.
- [agent-guardrails.md](agent-guardrails.md) is what an agent may run without asking, and what it may not run at all.

Nothing here contradicts either. If something does, those two win.

## The daily loop

```bash
git switch main && git pull                      # start from an up-to-date trunk
git switch -c feature/read-the-mixed-dates       # one branch per task
# ... work, with one commit per working step ...
git pull --rebase origin main                    # main moved on: rebase onto it, never merge it in
git push --force-with-lease                      # after a rebase, the only safe force
gh pr create --base main                         # when the branch is done
```

`git pull --rebase origin main` replays your commits on top of the new `main`, so the branch stays a clean sequence of
decisions and `main` stays near-linear. Merging `main` into the branch instead works, and leaves a merge commit buried
in the branch that makes both harder to read.

## When a rebase hits a conflict

Two paths to the same place. Pick one and finish it.

**In VS Code:**

1. Open the source control view.
2. Open a file with conflicts and click "Resolve in merge editor".
3. Take incoming, take current, or edit the result in the bottom pane.
4. Save, then stage the file with the plus in the source control view.
5. Repeat for every conflicted file.
6. With nothing conflicted and everything staged, click the blue "Continue" button.
7. New conflicts from the next commit: back to step 2.
8. When the blue button turns into "Sync" with one or two numbers next to it, **stop**. Do not click it: sync would
   merge, and you are mid-rebase. Go to a terminal and run `git push --force-with-lease`.

**In a terminal:**

```bash
# edit the conflicted files, then
git add path/that/had/the/conflict.py
git rebase --continue
git status                      # new conflicts? resolve and continue again
git push --force-with-lease     # once the rebase is finished
```

`merge.conflictStyle zdiff3` and `rerere.enabled` below both pay for themselves here: the first shows what each side
changed rather than just the two results, and the second replays a resolution you have already done if the same
conflict comes back.

## Sizing a branch and a commit

Both should be atomic: one self-contained unit of work, named by what it does.

**A branch is too big** when it has to live for weeks to be finished, which breaks the trunk-based loop and means it was
never one unit: `feature/add-all-tests`, `feature/rewrite-the-whole-intake`.

**A branch is too small** when the history is noisier for having it: `feature/fix-typo`, `docs/change-one-word`. Fix it
on the branch it belongs to.

**Just right** is large enough to change the codebase meaningfully and small enough to review in one sitting:
`feature/read-the-mixed-date-formats`, `bug/duplicate-rows-counted-twice`, `docs/readme-setup`,
`refactor/split-the-intake-module`.

The same test applies to commits, and the word "and" is the tell. A commit called "Add the date parser, update the
README and fix the duplicate count" is three commits. Each one should leave the four checks green.

Going the other way, a commit per removed import is noise. Bundle the same kind of change into one: "Remove every
unused import" is a good commit, "Remove unused import in utils" is not.

## One-time machine setup

An identity cannot be shipped in a repo, and `init.defaultBranch` only affects repos you create:

```bash
git config --global user.name "Anders Henriksen"
git config --global user.email "anhenr.dev@gmail.com"
git config --global core.editor "code --wait"
git config --global init.defaultBranch main
```

Then the settings worth having everywhere. Each earns its place:

| Setting | What it does |
|---|---|
| `branch.sort -committerdate` | `git branch` lists what you actually work on first, not A to Z |
| `tag.sort version:refname` | `git tag` sorts 1.2 before 1.10 |
| `diff.algorithm histogram` | Diffs split the change the way a human would. Slower, worth it |
| `diff.mnemonicPrefix true` | Prefixes become `i/` `w/` `c/` (index, working tree, commit) instead of `a/` `b/` |
| `diff.renames true` | A rename shows as a rename, not a delete plus an add |
| `diff.colorMoved plain` | Lines that only moved are coloured apart from lines that changed. Invaluable reviewing a refactor |
| `merge.conflictStyle zdiff3` | Conflict markers include the common ancestor, so you can see what each side changed |
| `push.autoSetupRemote true` | `git push` on a new branch works instead of failing with a command to copy |
| `push.followTags true` | Annotated tags go up with the commits they point at |
| `fetch.prune` and `fetch.pruneTags` | Branches deleted by a merged pull request disappear from your list too |
| `rebase.autoSquash true` | `git commit --fixup=<sha>` gets squashed automatically on the next rebase |
| `rebase.autoStash true` | Uncommitted changes are stashed and restored around a rebase instead of aborting it |
| `rerere.enabled` and `rerere.autoupdate` | Git remembers a conflict resolution and replays it if the conflict returns |

```bash
git config --global branch.sort -committerdate
git config --global tag.sort version:refname
git config --global diff.algorithm histogram
git config --global diff.mnemonicPrefix true
git config --global diff.renames true
git config --global diff.colorMoved plain
git config --global merge.conflictStyle zdiff3
git config --global push.autoSetupRemote true
git config --global push.followTags true
git config --global fetch.prune true
git config --global fetch.pruneTags true
git config --global rebase.autoSquash true
git config --global rebase.autoStash true
git config --global rerere.enabled true
git config --global rerere.autoupdate true
```

Most blog posts include `push.default simple`. It has been the default since git 2.0, so setting it does nothing. The
list above mostly follows Scott Chacon's "How Core Git Developers Configure Git":
<https://blog.gitbutler.com/how-git-core-devs-configure-git/>.

Leave `core.autocrlf` alone. [.gitattributes](../../.gitattributes) sets `eol=lf` for every text file and overrides
`autocrlf` for everything it matches, which is the whole repo.

### Worth considering, not settled

```bash
# A typo in a command gets a suggested correction that waits for you to confirm.
# Use "prompt", not "immediate", which runs the guess for you.
git config --global help.autocorrect prompt

# Put the full staged diff under the message in the editor: a last-look review,
# and it makes the body much easier to write.
git config --global commit.verbose true
```

Two speed settings, machine-specific rather than universally right:

```bash
# Ask a background daemon what changed instead of scanning the working tree.
git config --global core.fsmonitor true

# Cache untracked-file state between commands. Test support first: the command says
# whether your filesystem handles it correctly.
git update-index --test-untracked-cache
git config --global core.untrackedCache true
```

Skip both if the clone sits inside a OneDrive-synced folder. The sync client and antivirus interfere with filesystem
change notifications, and a stale cache is worse than a slow `git status`.

### Checking what is in effect

```bash
git config --list --show-origin          # everything, with the file each setting came from
git config --local --list                # just this repo
git config --show-origin --get diff.algorithm   # where one setting comes from
```

Later settings win, and the repo's `.git/config` is read last, so `git config --local <key> <value>` overrides a global
for this clone only.

## Getting work back

Most "I lost it" moments are recoverable, as long as the work was committed at least once.

```bash
# Every position HEAD has held, including commits no branch points at any more.
git reflog
git switch -c recovered <sha-from-the-reflog>

# Commits that nothing points at, after a bad reset or a deleted branch.
git fsck --lost-found

# Put uncommitted work aside and bring it back.
git stash push -m "half-done parser"
git stash list
git stash pop

# Move one commit onto the branch you are on.
git cherry-pick <sha>

# Undo the last commit, keeping the changes staged.
git reset --soft HEAD~1

# Find the commit that broke something, in log2(n) steps.
git bisect start
git bisect bad                 # now
git bisect good <old-sha>      # a commit that worked
# test, then `git bisect good` or `git bisect bad` until it names the commit
git bisect reset

# Two branches checked out in two folders at once, no stashing between them.
git worktree add ../repo-hotfix hotfix/the-thing
git worktree remove ../repo-hotfix

# Who last touched these lines, and in which commit.
git blame path/to/file.py

# Stop tracking a file without deleting it (add it to .gitignore too).
git rm --cached path/to/file
```

There is no reflog for a file that was never committed. `git clean -fd`, `git reset --hard` and `git checkout -- .`
delete uncommitted and untracked work with nothing to recover it from, which is why
[agent-guardrails.md](agent-guardrails.md) makes an agent ask before any of them.

## Deleting a branch when it is done

Let the pull request delete the remote branch on merge, then tidy up locally:

```bash
git branch -d feature/the-thing            # refuses if it is not merged
git branch -D feature/the-thing            # force: you may be throwing work away
git push origin --delete feature/the-thing # if the merge did not do it
```

`fetch.prune true` above means a branch deleted on the remote stops showing in your list after the next fetch.
