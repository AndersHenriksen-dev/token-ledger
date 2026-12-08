# Project

One sentence on what this is and what it answers.

## How to run

```bash
uv sync
uv run pytest
```

Input files go in `data/raw/` and are never edited. Derived data is written to `data/processed/`, results to
`outputs/`. All three are git-ignored, so every result here is reproducible from the input and the code.

## What I built and why

What exists, in the order someone would read it. The design choices worth defending, each with its reason, and what is
deliberately not built.

## Data I did not trust

The problems in the input that could change the answer, with row counts, what was done about each, and the assumptions
that are now baked in. The full list is in [NOTES.md](NOTES.md).

## With one more day

The first thing I would do next and what it would buy. The check that would most raise confidence in the result.
