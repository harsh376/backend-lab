"""Reference solution for Brief 04: Numbered clauses.

Pattern: no stack needed. The hierarchy is written into the numbers, so a
dict from number to title plus a "current section" variable is enough.
"""

from __future__ import annotations

import re

HEADING = re.compile(r"^(\d+(?:\.\d+)*)\s+([A-Z].*)$")
ROOT = "(root)"


def _parse(text: str) -> tuple[dict[str, str], list[tuple[str | None, str]]]:
    titles: dict[str, str] = {}
    entries: list[tuple[str | None, str]] = []
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = HEADING.match(line)
        if match:
            current = match.group(1)
            titles[current] = match.group(2).strip()
        else:
            entries.append((current, line))
    return titles, entries


def _path(titles: dict[str, str], number: str | None) -> str:
    if number is None:
        return ROOT
    parts = number.split(".")
    labels = []
    for i in range(1, len(parts) + 1):
        key = ".".join(parts[:i])
        labels.append(f"{key} {titles.get(key, '(missing)')}")
    return " > ".join(labels)


def search(text: str, query: str) -> list[str]:
    q = query.strip().lower()
    if not q:
        return []
    titles, entries = _parse(text)
    return [
        f"{_path(titles, number)} | {line}"
        for number, line in entries
        if q in line.lower()
    ]


def section_text(text: str, number: str) -> list[str]:
    _, entries = _parse(text)
    return [
        line
        for current, line in entries
        if current is not None
        and (current == number or current.startswith(number + "."))
    ]
