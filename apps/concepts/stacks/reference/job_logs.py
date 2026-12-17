"""Reference solution for Brief 03: Nested job logs.

Part 1: scope tracking. The stack is just the open job names: BEGIN pushes,
a matching END pops, and an error is charged to the path the stack spells out.
Nothing flows back to the parent, so there is no separate state to suspend.
Part 2: suspend-and-resume, the full template. The current state is
(current, count), where current is the job's path. On BEGIN, push the outer
state and reset; on END, pop the outer state and fold the finished job's count
into it; otherwise update the current state. Jobs still open at EOF are closed.
"""

from __future__ import annotations

NO_JOB = "(no job)"


def errors_by_job(text: str) -> tuple[dict[str, int], list[str]]:
    counts: dict[str, int] = {}
    problems: list[str] = []
    stack: list[str] = []  # open job names, outermost first

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("BEGIN "):  # starts a nested context
            stack.append(line[len("BEGIN ") :].strip())
        elif line.startswith("END "):  # ends a nested context
            name = line[len("END ") :].strip()
            if stack and stack[-1] == name:
                stack.pop()  # nothing to combine: the parent resumes as is
            else:
                problems.append(f"line {line_no}: END {name} without matching BEGIN")
        elif line.startswith("ERROR"):  # charge it to the path the stack spells out
            key = " > ".join(stack) or NO_JOB
            counts[key] = counts.get(key, 0) + 1
    problems.extend(f"unclosed BEGIN {name}" for name in stack)
    return counts, problems


def errors_including_children(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    stack: list[tuple[str | None, int]] = []  # suspended outer states
    current: str | None = None  # current job's path: None means outside every job
    count = 0

    def close(current: str, count: int) -> tuple[str | None, int]:
        out[current] = out.get(current, 0) + count  # this job is finished
        outer, outer_count = stack.pop()
        return outer, outer_count + count  # combine(outer, current)

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("BEGIN "):  # starts a nested context
            name = line[len("BEGIN ") :].strip()
            stack.append((current, count))  # stack.append(outer_state)
            # reset_current_state()
            current, count = (f"{current} > {name}" if current else name), 0
        elif line.startswith("END "):  # ends a nested context
            name = line[len("END ") :].strip()
            if current is not None and current.rsplit(" > ", 1)[-1] == name:
                current, count = close(current, count)
        elif line.startswith("ERROR") and current is not None:
            count += 1  # update_current_state(token)
    while current is not None:  # jobs still open at the end of the input
        current, count = close(current, count)
    return out
