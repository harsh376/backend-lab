"""Reference solution for Brief 06: Config sections.

Pattern: state machine, not a stack. Section headers carry their full dotted
path, so the only context is the current section and whether the previous key
is still accepting continuation lines.
"""

from __future__ import annotations


def parse_config(text: str) -> dict[str, str]:
    config: dict[str, str] = {}
    section = ""
    open_key: str | None = None  # key that can still receive continuation lines

    for line_no, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            open_key = None  # a blank line ends a continuation
            continue
        if stripped.startswith(("#", ";")):
            continue
        if raw[0] in " \t":
            if open_key is None:
                raise ValueError(f"line {line_no}: continuation without a key")
            current = config[open_key]
            config[open_key] = f"{current}\n{stripped}" if current else stripped
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            name = stripped[1:-1].strip()
            if not name:
                raise ValueError(f"line {line_no}: empty section name")
            section, open_key = name, None
            continue
        if "=" not in stripped:
            raise ValueError(f"line {line_no}: expected key = value")
        key, value = (part.strip() for part in stripped.split("=", 1))
        if not key:
            raise ValueError(f"line {line_no}: missing key")
        full = f"{section}.{key}" if section else key
        config[full] = value  # a repeated key keeps its first position, last value
        open_key = full
    return config


def find_keys(config: dict[str, str], query: str) -> list[str]:
    q = query.strip().lower()
    if not q:
        return []
    return [key for key in config if q in key.lower()]
