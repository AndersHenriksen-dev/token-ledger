---
name: spoken-summary
description: Turn NOTES.md and README.md into talking points for a three to five minute spoken walkthrough: what I built and why, what I did not trust in the data, what I would do with one more day. Use when finished work has to be presented out loud, recorded or handed over.
---

# Spoken summary

Make notes to speak from, not a script to read out. Short lines, the words I would actually say, numbers from the work
rather than adjectives about it.

Read [NOTES.md](../../../NOTES.md) and [README.md](../../../README.md) first, and the code if a claim needs checking.
Every number in the summary must come from something in the repo. If a number cannot be checked, leave it out.

Write the result to `outputs/spoken-summary.md` as three sections, with a time budget on each.

## 1. What I built and why (about 90 seconds)

- The goal in one sentence: the question the work answers, or the decision it supports.
- The deliverable: what exists now, and how someone runs it.
- Two or three design choices worth defending, each with its reason: why this shape, why not the heavier one. If a plain
  script or an existing integration was chosen over an agent, say that and say why.
- What is deliberately not built.

## 2. What I did not trust in the data (about 60 seconds)

- The two or three problems from "Data I do not trust" that could change the answer, each with its row count.
- For each: what was done about it, and the assumption that is now baked in.
- Anything still open, said plainly as open.

## 3. What I would do with one more day (about 60 seconds)

- The first thing to do next and what it would buy, not a wish list.
- The check or test that would most raise confidence in the result.
- What would have to change for this to run on real volumes or for someone else to own it.

## Then

End with one line on what to verify before trusting the output.

Read it out loud once against a clock. Over five minutes, cut from section 1 first: the data problems and the next step
are what a listener cannot work out for themselves.
