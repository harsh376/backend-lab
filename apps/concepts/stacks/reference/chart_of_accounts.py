"""Reference solution for Brief 02: Chart of accounts.

Part 1 (find): resolve-or-absorb. The stack holds (indent, name) of open groups.
Part 2 (totals): suspend-and-resume. Each frame carries a running total; closing
a frame emits it and folds it into the parent. Everything still open is closed
after the loop.
Part 3 (validate): the same loop, rejecting bad indentation before using it.
"""

from __future__ import annotations

INDENT = 2


def _parse_line(raw: str, line_no: int) -> tuple[int, str, int | None]:
    """Return (depth, name, value). value is None for a group."""
    indent = len(raw) - len(raw.lstrip(" "))
    if indent % INDENT:
        raise ValueError(f"line {line_no}: indentation must be a multiple of 2")
    body = raw.strip()
    if ":" in body:
        name, value = body.split(":", 1)
        try:
            return indent // INDENT, name.strip(), int(value.strip())
        except ValueError:
            raise ValueError(f"line {line_no}: amount is not an integer") from None
    return indent // INDENT, body, None


def _lines(text: str):
    """Yield (line_no, depth, name, value) for non-blank lines, validating nesting."""
    prev_depth, prev_is_account = -1, False
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        depth, name, value = _parse_line(raw, line_no)
        if depth > prev_depth + 1:
            raise ValueError(f"line {line_no}: indented more than one level")
        if depth > prev_depth and prev_is_account:
            raise ValueError(f"line {line_no}: an account cannot have children")
        prev_depth, prev_is_account = depth, value is not None
        yield line_no, depth, name, value


def find(text: str, key: str) -> list[str]:
    k = key.strip().lower()
    if not k:
        return []
    results: list[str] = []
    stack: list[tuple[int, str]] = []
    for _, depth, name, value in _lines(text):
        while stack and stack[-1][0] >= depth:
            stack.pop()
        label = name if value is None else f"{name}: {value}"
        if k in name.lower():
            results.append(" > ".join([n for _, n in stack] + [label]))
        if value is None:
            stack.append((depth, name))
    return results


def totals(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    stack: list[list] = []  # frames: [depth, path, running_total]

    def close_top() -> None:
        _, path, total = stack.pop()
        out[" > ".join(path)] = total
        if stack:
            stack[-1][2] += total  # resume the parent and absorb the child's total

    for _, depth, name, value in _lines(text):
        while stack and stack[-1][0] >= depth:
            close_top()
        if value is None:
            parent = stack[-1][1] if stack else ()
            stack.append([depth, (*parent, name), 0])
        elif stack:
            stack[-1][2] += value
    while stack:
        close_top()
    return out


def validate(text: str) -> None:
    for _ in _lines(text):
        pass
