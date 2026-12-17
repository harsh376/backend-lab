"""Reference solution for Brief 05: Outline tree.

Here a real tree is worth it: every query walks downward (descendants, subtree
sizes, rendering), which a flat list of paths makes awkward. Building it still
uses the same single pass with a stack; the stack just holds Node objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field

INDENT = 2


@dataclass
class Node:
    name: str
    children: list[Node] = field(default_factory=list)


def parse(text: str) -> Node:
    root = Node("")
    stack: list[tuple[int, Node]] = [(-1, root)]
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent % INDENT:
            raise ValueError(f"line {line_no}: indentation must be a multiple of 2")
        depth = indent // INDENT
        while stack[-1][0] >= depth:
            stack.pop()
        if depth > stack[-1][0] + 1:
            raise ValueError(f"line {line_no}: indented more than one level")
        node = Node(raw.strip())
        stack[-1][1].children.append(node)
        stack.append((depth, node))
    return root


def find_paths(root: Node, name: str) -> list[str]:
    out: list[str] = []

    def walk(node: Node, path: list[str]) -> None:
        for child in node.children:
            here = [*path, child.name]
            if child.name == name:
                out.append(" > ".join(here))
            walk(child, here)

    walk(root, [])
    return out


def _node_at(root: Node, path: str) -> Node | None:
    node = root
    for part in path.split(" > "):
        node = next((c for c in node.children if c.name == part), None)
        if node is None:
            return None
    return node


def descendants(root: Node, path: str) -> list[str]:
    node = _node_at(root, path)
    if node is None:
        raise KeyError(path)
    out: list[str] = []
    stack = list(reversed(node.children))  # iterative pre-order
    while stack:
        current = stack.pop()
        out.append(current.name)
        stack.extend(reversed(current.children))
    return out


def subtree_sizes(root: Node) -> dict[str, int]:
    sizes: dict[str, int] = {}

    def size(node: Node, path: list[str]) -> int:
        total = 1
        for child in node.children:
            total += size(child, [*path, child.name])
        if path:
            sizes[" > ".join(path)] = total - 1  # descendants only
        return total

    size(root, [])
    return sizes


def render(root: Node) -> str:
    lines: list[str] = []

    def walk(node: Node, depth: int) -> None:
        for child in node.children:
            lines.append(" " * (INDENT * depth) + child.name)
            walk(child, depth + 1)

    walk(root, 0)
    return "\n".join(lines)
