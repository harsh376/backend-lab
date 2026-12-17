# Brief 01 — Section search

**Time box:** 45 minutes (Part 1 in 30, Part 2 in 15) · **File:** `section_search.py`

## Context

The audit team keeps firm guidance in markdown. Reviewers want to search it and
see *where* each hit lives, as a heading trail, without opening the document.

## Input

One string, one item per line.

- A **heading** is a line that, after stripping surrounding whitespace, starts
  with 1–6 `#` characters, then a space, then a non-empty title. The number of
  `#` is its level.
- Every other non-blank line is **content**. Strip surrounding whitespace.
  `#hashtag`, a bare `#`, and `####### seven` are content, not headings.
- Blank lines are ignored.
- A content line belongs to the most recent heading at every level above it.
  Levels can be skipped (`##` followed by `####`). A new heading at level L
  closes every open heading at level L or deeper.

## Part 1 — Index and search

Implement:

- `build_index(text) -> list[(path, line_no, text)]`: one entry per content
  line, in document order. `path` is a tuple of heading titles from outermost
  to innermost (empty for content before any heading). `line_no` is 1-based
  and counts every line, including blank lines.
- `search(index, query) -> list[str]`: every content line where the query
  appears, case-insensitive, **in the line or in any heading of its path**.
  Format: `Heading > Sub > Sub | line`. Use `(root)` for an empty path. Return
  matches in document order. A blank query returns `[]`.

### Example

```text
Firm handbook draft.
# Tax Guide
Read this first.
## Deductions
Home office rules apply.
### Mileage
Rate is 58 cents per mile.
Keep a mileage log.
## Credits
Child tax credit.
# Audit Checklist
Confirm mileage log exists.
```

```text
search(index, "mileage")
Tax Guide > Deductions > Mileage | Rate is 58 cents per mile.
Tax Guide > Deductions > Mileage | Keep a mileage log.
Audit Checklist | Confirm mileage log exists.

search(index, "credit")   ->  ["Tax Guide > Credits | Child tax credit."]
search(index, "vat")      ->  []
```

## Part 2 — Group by section

`sections(text) -> list[(path_str, lines)]`: every section that has at least
one content line, in document order, with its lines. Use the same path format
(`(root)` for content before any heading). Headings with no content of their
own are left out.

```text
sections("# A\n## B\ntext\n# C")  ->  [("A > B", ["text"])]
```

## Clarify before you code

- What exactly counts as a heading? (Answered above, but ask anyway.)
- Does a search match headings, content, or both? Substring or whole word?
- Several matches: all of them, in what order, in what format?
- What should content before the first heading look like?

## Done when

`uv run pytest apps/concepts/stacks/section_search_test.py` passes, you can
state the time and space complexity, and you can say what would change if the
same index had to answer thousands of searches.
