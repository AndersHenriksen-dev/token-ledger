---
name: explain-pr
description: Explain a pull request in plain English from its description and diff. Use when asked to explain, summarise or review a pull request.
---

# Explain a pull request

Get the description and the whole diff first: `gh pr view <number>` and `gh pr diff <number>` for a pull request on
GitHub, or `git diff main...<branch>` and the commit messages for a local branch. Then answer the four questions below.

Pull request. Description: [the description]. Diff: [the diff]. In plain English:

1. What is this changing?
2. What is the user-facing impact?
3. What edge cases might it affect?
4. Three questions I should ask the developer.
