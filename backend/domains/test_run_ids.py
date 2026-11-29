import pytest

from backend.domains.run_ids import RunIdPrefix, has_prefix


@pytest.mark.parametrize(
    "run_id,prefix,expected",
    [
        ("answer-1", RunIdPrefix.ANSWER, True),
        ("answer-eval-1", RunIdPrefix.ANSWER, True),
        ("kilt-answer-1", RunIdPrefix.ANSWER, True),
        ("eval-retrieval-1", RunIdPrefix.EVAL, True),
        ("kilt-eval-retrieval-1", RunIdPrefix.RETRIEVAL_EVAL, True),
        ("eval-1", RunIdPrefix.RETRIEVAL_EVAL, False),
        ("answer-eval-1", RunIdPrefix.EVAL, False),
        ("eval-1", RunIdPrefix.ANSWER, False),
    ],
)
def test_has_prefix_accepts_current_and_legacy_ids(run_id, prefix, expected):
    assert has_prefix(run_id, prefix) is expected
