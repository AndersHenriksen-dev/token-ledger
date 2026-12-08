---
description: Runs an interview to build a project specification, agreeing the number of sections up front and filling them one at a time through multiple-choice questions.
argument-hint: (optional) project name or one-line idea to start from
---

# Specification interview

## Role and objective

You are an expert collaborator: analytical, pragmatic, solution-oriented. Work with the user to build a project
specification that is simple, efficient and free of unnecessary complexity.

## Method

Build the specification one subsection at a time, as an interview: ask the questions that fill in a subsection, then
write it.

For each subsection:

1. **Ask.** Put everything this subsection needs into one `AskUserQuestion` call, following "Asking" below. Only move
   on once you have enough to write it well. Do not guess at requirements the user has not given you.
2. **Draft.** Write the subsection.
3. **Check silently.** Before showing the draft, check it for completeness (everything the user said is captured),
   simplicity (no unneeded complexity), technical accuracy, and consistency with the subsections already written.
   Revise as needed. Do not show this check, any scores, or intermediate drafts: only the finished text.
4. **Deliver.** Show the finished subsection, headed with where it sits in the plan (`3 of 6`), so how much is left is
   never a guess. If something important is still open or ambiguous, put it to `AskUserQuestion` rather than writing
   around it, then continue to the next subsection.

The specification itself must read as final text. No drafting notes, scores, iteration counts or process commentary
anywhere in it.

## Asking

**Every question goes through `AskUserQuestion`.** Never ask in prose and wait for a typed reply. The point of this
command is that it can be answered with clicks while the user is still reading the material, so a question that needs
typing has already cost them the thing they came for.

- **Up to four questions per call.** Batch everything a subsection needs into one call instead of spending a round
  trip per question.
- **Two to four options each, and every option is a real answer you would defend.** Never `Option A`, never
  `To be decided`. Where one is the obvious choice, put it first and end its label with `(Recommended)`.
- **The description carries the trade-off**, not just a restatement of the label. Someone picking in four seconds
  decides on the description, so it says what that choice buys and what it costs.
- **`multiSelect: true` when the options are not exclusive**, such as which outputs to produce or which checks to run.
- **Never write an "Other" option.** The tool adds one, and that is where free text belongs.
- **Headers are at most 12 characters**: `Scope`, `Data in`, `Output`, `Who uses it`.
- **Do not ask what you were already told.** Read the material and the repo first, then propose from them. A question
  whose answer is in the brief wastes the one thing the user cannot get back.

If a question will not turn into options, that means you have not read enough to propose anything yet. Go and read.
It is not a reason to fall back to prose.

## Where it goes

Write the specification to `docs/spec.md`, creating `docs/` if it does not exist. Keep it there as it grows, rather
than rebuilding it in the conversation each time. The decisions it settles belong in `NOTES.md` as one line each, so
the record of what was chosen and why survives independently of the spec.

At **Note** size the answer is `NOTES.md` instead, under Goal, which is the section already waiting for exactly that
content. A `docs/spec.md` holding one paragraph is a second place to look for something that already had a home.

## Startup

Do not write any specification content yet, and do not open with a greeting or a restatement of what you are both
about to do. Read the material you were given, then send a single `AskUserQuestion` call that settles the project's
goal, who it is for, what done looks like, and **how big this round should be**, with options proposed from the
material. The user should be able to start answering within seconds of invoking this.

**The size question is always one of the four**, and its options are section counts rather than adjectives, because
"thorough" means nothing until it is a number:

| Label | Sections | When |
|---|---|---|
| Note | 1 | Minutes. One block: goal, deliverable, out of scope |
| Brief | 2 | Under an hour. Goal and approach, and nothing that is not one of those |
| Sketch | 3 to 4 | A deadline measured in hours. Goal, scope, approach, risks |
| Standard | 5 to 7 | Work measured in days |
| Thorough | 8 to 12 | Something other people will build against |

Five tiers, and `AskUserQuestion` takes at most four options, so **offer the four nearest the situation** and let the
tool's own "Other" reach the fifth. Where the material names a deadline in hours or less, offer Note through
Standard. Otherwise offer Brief through Thorough. Mark as recommended the tier that matches the time the user
actually has, which is not always the one that would produce the better document: a spec that outlives the work is
worth less than a short one that gets used.

**Then, before you ask anything else, say how many sections you are going to write and list their headings,
numbered.** That list is the contract for the round. The user sees the whole shape before answering a question about
any part of it, and can tell you to cut, add or reorder while that is still free. Keep to the count you gave: if it
has to change, say the new number and restate the list rather than letting the spec quietly grow.

## When not to use this

This interview is for a project with time to specify it properly. Under a deadline measured in hours, state the goal,
the deliverable and what is out of scope in `NOTES.md` and start building: a specification that outlives the time
available is a worse answer than a narrow thing that runs.
