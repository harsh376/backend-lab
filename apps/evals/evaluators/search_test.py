from pathlib import Path

from apps.evals.datasets.dataset import load_cases
from apps.evals.evaluators.answers import summarize_answers
from apps.evals.evaluators.search import evaluate_search, searched_page_ids

CASE = load_cases(Path(__file__).parents[1] / "datasets/musique-v1/dev.json")[0]
GOLD = [e.wikipedia_id for e in CASE.evidence_sets[0]]


def output(steps, **result):
    return {"status": "COMPLETED", "result": {"search_steps": steps, **result}}


def test_recall_counts_every_search_top_ten_only():
    filler = [f"x{i}" for i in range(10)]
    steps = [
        {"query": "q", "ranked_page_ids": [GOLD[0], *filler]},
        {"query": "#1", "ranked_page_ids": [*filler, GOLD[1]]},
    ]
    assert searched_page_ids(steps) == [GOLD[0], *filler]
    scores = evaluate_search(
        CASE,
        output(
            steps,
            model_calls=3,
            usage={"prompt_tokens": 900, "completion_tokens": 40},
            model_timing={"wall_ms": 9000, "prefill_ms": 2500, "decode_ms": 6000},
        ),
    )
    assert scores["search_recall@10"] == 1 / len(GOLD)
    assert scores["search_complete@10"] == 0.0
    assert scores["searches"] == 2
    assert scores["model_calls"] == 3
    assert scores["prompt_tokens"] == 900
    assert scores["model_wall_ms"] == 9000
    assert scores["prefill_ms"] == 2500
    assert scores["decode_ms"] == 6000
    assert scores["load_ms"] is None

    steps[1]["ranked_page_ids"] = [GOLD[1]]
    scores = evaluate_search(CASE, output(steps))
    assert scores["search_complete@10"] == (1.0 if len(GOLD) == 2 else 0.0)


def test_no_search_is_unscored_and_failures_are_skipped():
    scores = evaluate_search(CASE, output([], model_calls=1))
    assert scores["search_recall@10"] is None
    assert scores["searches"] == 0
    assert "searches" not in evaluate_search(CASE, {"status": "FAILED"})


def test_summary_counts_outcomes_and_averages_search():
    def run(correct, abstained, recall, stop_reason=None):
        return {
            "output": {"status": "COMPLETED", "result": {"abstained": abstained}},
            "evaluators": {
                "answer_correctness": {"correctness": correct},
                "search": {
                    "search_recall@10": recall,
                    "searches": 2,
                    "stop_reason": stop_reason,
                },
            },
        }

    summary = summarize_answers(
        [
            run(1, False, 1.0),
            run(0, False, 0.5),
            run(0, True, None, "plan_fallback: invalid JSON"),
        ]
    )
    assert summary["search"]["stop_reasons"] == {"plan_fallback": 1}
    assert (summary["right"], summary["wrong"], summary["abstained"]) == (1, 1, 1)
    assert summary["right_when_answered"] == 0.5
    assert summary["search"]["search_recall@10"] == 0.75
    assert summary["search"]["search_recall@10_count"] == 2
    assert summary["search"]["searches"] == 2


def test_summary_counts_partial_answers_within_right_and_wrong():
    def run(correct, partial):
        return {
            "output": {"status": "COMPLETED", "result": {"partial": partial}},
            "evaluators": {"answer_correctness": {"correctness": correct}},
        }

    summary = summarize_answers([run(1, True), run(0, True), run(1, False)])
    assert (summary["right"], summary["wrong"]) == (2, 1)
    assert (summary["partial"], summary["partial_right"]) == (2, 1)
