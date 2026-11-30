"""Search coverage and cost of an answer run, from the searches it recorded."""

from apps.evals.evaluators.retrieval import recall_at_k
from apps.evals.models import EvalCase

SEARCH_DEPTH = 10
SEARCH_METRICS = ("search_recall@10", "search_complete@10")
COST_METRICS = ("searches", "model_calls", "prompt_tokens", "completion_tokens")


def searched_page_ids(steps: list[dict], depth: int = SEARCH_DEPTH) -> list[str]:
    """Distinct pages in the top `depth` of any search, in first-seen order."""
    pages: dict[str, None] = {}
    for step in steps:
        pages.update(dict.fromkeys(step["ranked_page_ids"][:depth]))
    return list(pages)


def evaluate_search(case: EvalCase, output: dict) -> dict:
    """Recall over everything a run searched, plus what the run cost.

    A run that made no search (the oracle) is unscored for recall.
    """
    if output["status"] != "COMPLETED":
        return {"reason": "Answer run did not complete."}
    result = output["result"]
    steps = result.get("search_steps") or []
    pages = searched_page_ids(steps)
    recall = recall_at_k(case, pages, len(pages)) if pages else None
    usage = result.get("usage") or {}
    return {
        "search_recall@10": recall,
        "search_complete@10": None if recall is None else float(recall == 1),
        "searches": len(steps),
        "model_calls": result.get("model_calls", 0),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "stop_reason": result.get("stop_reason"),
        "depth": SEARCH_DEPTH,
    }
