# Brief 06 — Config sections

**Time box:** 40 minutes · **File:** `config_sections.py`

## Context

Each agent workflow ships with a small INI-style config. The platform loads it
into a flat dictionary so other services can look up `database.replica.host`
directly.

## Input

```text
# service config
name = backend
debug = false

[database]
host = db.internal
port = 5432

[database.replica]
host = replica.internal

[features]
flags =
  search
  citations
owner = platform-team
; override
[database]
port = 6432
```

Rules, checked in this order for each line:

1. A **blank** line is skipped and **ends any continuation**.
2. A line whose stripped text starts with `#` or `;` is a comment; skip it.
3. A line that starts with a **space or tab** continues the previous key's
   value. Join with `\n` (if the value was empty, the line becomes the value).
   With no key open (start of file, after a section header, after a blank
   line), raise `line N: continuation without a key`.
4. `[name]` opens a section. The name is the **full** dotted path
   (`[database.replica]` isn't relative to the previous section). An empty
   name raises `line N: empty section name`. A section can be opened again
   later.
5. `key = value` splits on the **first** `=` and strips both sides. The stored
   key is `section.key`, or just `key` before any section. A repeated key keeps
   its original position and takes the new value. An empty key raises
   `line N: missing key`.
6. Anything else raises `line N: expected key = value`.

## Tasks

- `parse_config(text) -> dict[str, str]`
- `find_keys(config, query) -> list[str]`: keys containing the query,
  case-insensitive, in first-seen order. A blank query gives `[]`.

```text
{"name": "backend", "debug": "false",
 "database.host": "db.internal", "database.port": "6432",
 "database.replica.host": "replica.internal",
 "features.flags": "search\ncitations", "features.owner": "platform-team"}

find_keys(config, "HOST")  ->  ["database.host", "database.replica.host"]
```

## Clarify before you code

- Are section names relative to the previous section, or full paths?
- What ends a multi-line value?
- If a key repeats, which value wins, and where does it sit in the output?

## Done when

All tests in `config_sections_test.py` pass, and you can draw the states your
parser moves between and the line types that move it from one to another.
