"""Workflow ID prefixes for answer and eval runs, independent of corpus."""

from enum import StrEnum

# Runs started before 2026-11-29 carry this in front of the prefix. Their
# histories stay readable.
_LEGACY_PREFIX = "kilt-"


class RunIdPrefix(StrEnum):
    ANSWER = "answer-"
    ANSWER_EVAL = "answer-eval-"
    EVAL = "eval-"
    RETRIEVAL_EVAL = "eval-retrieval-"


def has_prefix(run_id: str, prefix: RunIdPrefix) -> bool:
    return run_id.removeprefix(_LEGACY_PREFIX).startswith(prefix)
