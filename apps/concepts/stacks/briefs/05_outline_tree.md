# Brief 05 — Outline tree

**Time box:** 45 minutes · **File:** `outline_tree.py`

## Context

The knowledge base's topic outline is edited as indented text. The product
needs to list everything under a topic, count how big each area is, and write
the outline back out after edits.

## Input

```text
Tax
  Deductions
    Home office
    Mileage
  Credits
    Child
Audit
  Sampling
    Mileage
  Sign-off
```

Two spaces per level; blank lines are ignored. Names repeat across branches
(`Mileage`).

## Tasks

The `Node` dataclass is provided: `Node(name, children)`.

1. `parse(text) -> Node`: return an unnamed root, `Node("")`, whose children are
   the top-level lines. Raise `ValueError` for bad indentation, with the same
   messages as Brief 02: `line N: indentation must be a multiple of 2` and
   `line N: indented more than one level`.
2. `find_paths(root, name) -> list[str]`: the full path of every node whose
   name is exactly `name`, in pre-order (a node before its children, children
   in order).
3. `descendants(root, path) -> list[str]`: names of every node below the node
   at `path` (`"Tax > Deductions"`), in pre-order. Raise `KeyError` for an
   unknown path.
4. `subtree_sizes(root) -> dict[str, int]`: the path of every node → how many
   nodes sit below it.
5. `render(root) -> str`: the outline as text again, two spaces per level, no
   trailing newline. `render(parse(text)) == text` for well-formed input.

```text
find_paths(root, "Mileage")  ->  ["Tax > Deductions > Mileage",
                                  "Audit > Sampling > Mileage"]
descendants(root, "Tax")     ->  ["Deductions", "Home office", "Mileage",
                                  "Credits", "Child"]
subtree_sizes(root)["Tax"]   ->  5
```

## Clarify before you code

- Is a real tree worth building here, or would a flat list of paths do? Why?
- Pre-order or level-order for `descendants`?
- Will the input ever be deep enough to worry about recursion limits?

## Done when

All tests in `outline_tree_test.py` pass, and you can name the queries that
made the tree worth building, compared with Brief 02's flat approach.
