---
name: data-intake-check
description: Profile every input file before building anything on it: row and column counts, types, missing values, duplicates, date and time zone formats, units and currencies, extreme values, test records and personal data. Writes what it cannot trust to NOTES.md. Use on any new or unfamiliar data, before writing code that depends on it.
---

# Data intake check

Run this before writing the code that uses the data. The point is to find what is wrong with the input while there is
still time to design around it, and to be able to say afterwards exactly what was not trusted and why.

Read the files, do not edit them. Everything in `data/raw/` stays as it arrived.

## 1. What is in front of me

For each file in `data/raw/`:

- File name, size, format and encoding. Note a BOM, an unusual delimiter, or a spreadsheet with several sheets.
- Row and column counts, per sheet or table. Say whether the header is really on the first row.
- Every column: its name, the type it should be, the type it actually parses as, and three example values.

## 2. What is missing or repeated

- Missing values per column, as a count and a share. Separate a true blank from `NA`, `-`, `null`, `0` and an empty string.
- Exact duplicate rows, and duplicate keys where a key should be unique.
- Near duplicates: the same entity written differently. Casing, extra whitespace, punctuation, abbreviations, swapped
  word order, accents and spelling variants in names and labels. Report how many groups collapse and how many rows that
  moves, rather than assuming they are the same thing.
- Rows that look like test or placeholder data: obviously fake names, `test`, `asdf`, `example.com`, round numbers,
  dates in 1900 or 2099, ids out of range.

## 3. What could be read two ways

- Dates and timestamps: every distinct format present. Whether `03/04` is March or April, which rows are ambiguous, and
  the full date range. Dates outside a sensible range for the task.
- Time zones and offsets: naive against aware, mixed offsets, daylight saving boundaries, timestamps that look shifted
  by a whole number of hours.
- Units and currencies: which column says which, rows where the unit is missing, more than one currency mixed in one
  column, decimal comma against decimal point, thousands separators.
- Signs and magnitudes: negative values where only positive make sense, zeros that mean "unknown", values far outside
  the rest of the column.
- Categories: the full set of distinct values per categorical column, with counts. Values that appear once or twice are
  usually typos or a category nobody documented.

## 4. What must be handled with care

- Columns holding personal or sensitive data. Name them, and keep their values out of logs, outputs and anything shown
  on screen unless the task needs them.
- Join keys: whether they are unique on each side, how many rows do not match, and in which direction. Say what the
  unmatched rows have in common.

## 5. Write it down

Add what you found to the "Data I do not trust" section of [NOTES.md](../../../NOTES.md). One bullet per problem, each
with:

- what is wrong,
- how many rows it affects and how to find them again (the column and the filter),
- what was done about it: handled, ignored on purpose, or still open,
- the assumption made, if one was needed.

Keep the problems that change an answer at the top. A problem worth mentioning out loud later is worth a row count now.

Then say in one or two sentences whether the data is good enough for the planned build, and name the single problem most
likely to make the result wrong.
