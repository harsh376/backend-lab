# Brief 03 — Nested job logs

**Time box:** 40 minutes (Part 1 in 25, Part 2 in 15) · **File:** `job_logs.py`

## Context

The nightly reconciliation pipeline writes one log. Jobs start sub-jobs, and
on-call wants to know which job each error came from without reading the
whole file.

## Input

One log entry per line, already stripped of timestamps.

- `BEGIN <job>` opens a job. `END <job>` closes it. Jobs nest.
- Any other line belongs to the innermost open job. After a child job ends,
  lines belong to its parent again.
- A line starting with `ERROR` is an error. Other lines (`INFO ...`) are ignored.

```text
BEGIN nightly
INFO start
BEGIN import
ERROR row 87 bad date
END import
BEGIN reconcile
BEGIN bank
INFO matched 40
END bank
BEGIN ledger
ERROR missing account 4010
ERROR missing account 4020
END ledger
ERROR reconcile summary failed
END reconcile
END nightly
ERROR outside any job
```

## Part 1 — Errors by job

`errors_by_job(text) -> (counts, problems)`

- `counts`: job path (`outer > inner`) → number of `ERROR` lines **directly**
  inside it. Use `(no job)` for errors outside every job. Leave out jobs with
  no errors.
- `problems`, in this order:
  - `line N: END <job> without matching BEGIN` when an `END` doesn't name the
    innermost open job. Ignore that line and carry on.
  - `unclosed BEGIN <job>` for each job still open at the end, outermost first.

```text
counts   = {"nightly > import": 1, "nightly > reconcile > ledger": 2,
            "nightly > reconcile": 1, "(no job)": 1}
problems = []
```

Broken input:

```text
BEGIN a
ERROR x
END b
BEGIN c
ERROR y
```

```text
counts   = {"a": 1, "a > c": 1}
problems = ["line 3: END b without matching BEGIN",
            "unclosed BEGIN a", "unclosed BEGIN c"]
```

## Part 2 — Roll up to parents

`errors_including_children(text) -> dict[str, int]`: **every** job path
(including jobs with zero errors) → errors inside it **or any job nested in
it**. Errors outside every job are not counted. Jobs still open at the end are
closed then. If the same path appears more than once (a retried sibling job),
add the counts together.

```text
{"nightly": 4, "nightly > import": 1, "nightly > reconcile": 3,
 "nightly > reconcile > bank": 0, "nightly > reconcile > ledger": 2}
```

## Clarify before you code

- What should a mismatched `END` do: be skipped, or close jobs until a match?
  (Here: skip it and report it.)
- Do errors count only for the innermost job, or for every open job?
- Should jobs with zero errors appear in the result?

## Done when

All tests in `job_logs_test.py` pass, and you can explain how Part 1's state
differs from Part 2's.
