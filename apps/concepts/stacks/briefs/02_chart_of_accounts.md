# Brief 02 — Chart of accounts

**Time box:** 45 minutes (Part 1 in 15, Part 2 in 20, Part 3 in 10) ·
**File:** `chart_of_accounts.py`

## Context

A client sends their chart of accounts as an indented text export. The audit
platform needs to find accounts by name and total every group.

## Input

```text
Assets
  Current
    Cash: 1200
    Receivables: 300
  Fixed
    Equipment: 5000
  Intangible
Liabilities
  Current
    Payables: 450
    Accrued Wages: 150
Equity
  Retained Earnings: -200
```

- Each level is indented **2 spaces** more than its parent. Top-level lines have
  no indentation.
- `Name: amount` is an **account** (the amount is an integer and may be
  negative). A line without a colon is a **group**.
- Blank lines are ignored. Group names repeat in different branches (two
  `Current` groups above).

## Part 1 — Find

`find(text, key) -> list[str]`: every line (group or account) whose **name**
contains `key`, case-insensitive, as its full path joined by ` > `. Show
accounts with their amount. Return them in document order; a blank key gives `[]`.

```text
find(chart, "current")   ->  ["Assets > Current", "Liabilities > Current"]
find(chart, "payables")  ->  ["Liabilities > Current > Payables: 450"]
find(chart, "ables")     ->  ["Assets > Current > Receivables: 300",
                              "Liabilities > Current > Payables: 450"]
```

## Part 2 — Totals

`totals(text) -> dict[str, int]`: for **every group**, the sum of all accounts
anywhere beneath it. An empty group totals 0.

```text
{"Assets": 6500, "Assets > Current": 1500, "Assets > Fixed": 5000,
 "Assets > Intangible": 0, "Liabilities": 600, "Liabilities > Current": 600,
 "Equity": -200}
```

## Part 3 — Validate

`validate(text) -> None` raises `ValueError` whose message starts with
`line N:` for the first problem found, using these exact messages:

| Problem | Message |
|---|---|
| Indentation not a multiple of 2 | `line N: indentation must be a multiple of 2` |
| More than one level deeper than the line above (or indented first line) | `line N: indented more than one level` |
| A line nested under an account | `line N: an account cannot have children` |
| Amount isn't an integer | `line N: amount is not an integer` |

## Clarify before you code

- How do I know a line's level, and what if indentation is inconsistent?
- Does a search match group names, account names, or both? Should amounts be shown?
- Is a group with no accounts total 0, or left out?

## Done when

All tests in `chart_of_accounts_test.py` pass, and you can explain why Part 1
can produce each result as soon as it reads a line, but Part 2 can't.
