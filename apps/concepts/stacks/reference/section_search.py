"""Reference solution for Brief 01: Section search.

Pattern: resolve-or-absorb. Each content line only needs its ancestors, and they
are known when the line is read, so the stack holds just (level, title) and every
entry is emitted immediately.

Part 2 needs whole sections, so it buffers lines and flushes on every heading
and once more after the loop (the final section).
"""

from __future__ import annotations

Entry = tuple[tuple[str, ...], int, str]  # (heading path, 1-based line number, text)


def parse_heading(line: str) -> tuple[int, str] | None:
    stripped = line.strip()
    level = len(stripped) - len(stripped.lstrip("#"))
    if not 1 <= level <= 6:
        return None
    rest = stripped[level:]
    if not rest.startswith(" ") or not rest.strip():
        return None
    return level, rest.strip()


def build_index(text: str) -> list[Entry]:
    entries: list[Entry] = []
    stack: list[tuple[int, str]] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        heading = parse_heading(raw)
        if heading:
            while stack and stack[-1][0] >= heading[0]:
                stack.pop()
            stack.append(heading)
        else:
            path = tuple(title for _, title in stack)
            entries.append((path, line_no, raw.strip()))
    return entries


def format_path(path: tuple[str, ...]) -> str:
    return " > ".join(path) or "(root)"


def search(index: list[Entry], query: str) -> list[str]:
    q = query.strip().lower()
    if not q:
        return []
    return [
        f"{format_path(path)} | {text}"
        for path, _, text in index
        if q in text.lower() or any(q in h.lower() for h in path)
    ]


def sections(text: str) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            path = tuple(title for _, title in stack)
            out.append((format_path(path), buffer.copy()))
            buffer.clear()

    for raw in text.splitlines():
        if not raw.strip():
            continue
        heading = parse_heading(raw)
        if heading:
            flush()
            while stack and stack[-1][0] >= heading[0]:
                stack.pop()
            stack.append(heading)
        else:
            buffer.append(raw.strip())
    flush()
    return out
