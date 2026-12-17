# Brief 04 — Numbered clauses

**Time box:** 30 minutes · **File:** `numbered_clauses.py`

## Context

Engagement letters arrive as plain text with numbered clauses. Partners want to
search a letter and pull out a whole clause, including its sub-clauses.

## Input

```text
Prepared for Acme Ltd.
1 Engagement
1.1 Scope
Covers FY2026 statements.
1.2 Fees
Fixed fee of 12000.
3 copies of the report will be issued.
2 Procedures
2.1 Revenue
2.1.1 Cut-off testing
Sample 25 invoices near year end.
2.2 Expenses
Review fees paid to vendors.
2.4.1 Payroll
Recompute fees for contractors.
21 Appendix
Glossary of fee terms.
```

- A **heading** is a number (`2`, `2.1`, `2.1.1`), a space, then a title that
  **starts with a capital letter**. `3 copies of the report…` is content.
- A heading's parent is its number with the last part removed (`2.1.1` → `2.1`).
  A parent number may never appear (`2.4` above).
- Every other non-blank line is content and belongs to the most recent heading.
  Content before any heading is `(root)`.

## Part 1 — Search

`search(text, query) -> list[str]`: content lines containing the query
(case-insensitive), in document order, formatted as the numbered path, ` | `,
then the line. A missing parent shows as `<number> (missing)`.

```text
search(letter, "fee")
1 Engagement > 1.2 Fees | Fixed fee of 12000.
2 Procedures > 2.2 Expenses | Review fees paid to vendors.
2 Procedures > 2.4 (missing) > 2.4.1 Payroll | Recompute fees for contractors.
21 Appendix | Glossary of fee terms.

search(letter, "acme")  ->  ["(root) | Prepared for Acme Ltd."]
```

## Part 2 — Section text

`section_text(text, number) -> list[str]`: content lines of that section and
every subsection, in document order. `"2"` includes `2.1.1` but **not** `21`.
An unknown number gives `[]`.

```text
section_text(letter, "2")  ->  ["Sample 25 invoices near year end.",
                                "Review fees paid to vendors.",
                                "Recompute fees for contractors."]
```

## Clarify before you code

- How do I tell a heading from content that starts with a number?
- What if a parent clause is missing?
- Should `section_text("2")` include sub-clauses? What about `21`?

## Done when

All tests in `numbered_clauses_test.py` pass, and you can explain why this one
doesn't need a stack.
