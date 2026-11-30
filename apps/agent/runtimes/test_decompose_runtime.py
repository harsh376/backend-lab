import pytest
from temporalio.converter import DataConverter

from apps.agent.models import (
    AnswerRequest,
    AnswerResult,
    ArticleEvidence,
    Decomposition,
    Paragraph,
)
from apps.agent.runtimes import decompose_runtime as module
from backend.budget import Reservation


def paragraph(n):
    return Paragraph(f"v:{n}:0", "v", str(n), 0, f"T{n}", f"text {n}")


def scripted(plan, hop_answers, final, *, quote=None):
    """Fake activities: hops answer from a table keyed by the searched query."""
    calls = []

    async def execute(name, data, **kwargs):
        calls.append((name, getattr(data, "question", None)))
        if name == "decompose_question":
            return Decomposition(plan, usage={"prompt_tokens": 10}, usage_cost_usd=0.01)
        if name.startswith("quote_"):
            return quote
        if name == "retrieve_answer_evidence":
            n = len([c for c in calls if c[0] == name])
            return [ArticleEvidence(str(n), "v", str(n), f"T{n}", [f"text {n}"])]
        if name == "synthesize_answer":
            if data.evidences is None:
                assert data.question == "Who led the band?"
                return final
            answer = hop_answers[data.question]
            return answer
        if name == "record_answer_result":
            return None
        raise AssertionError(name)

    return execute, calls


def hop(text, n):
    return AnswerResult(
        text, "", [paragraph(n)], usage={"prompt_tokens": 100}, usage_cost_usd=0.02
    )


async def test_plan_searches_each_step_with_earlier_answers(monkeypatch):
    final = AnswerResult("Ann", "", [paragraph(2)], usage={"prompt_tokens": 60})
    execute, calls = scripted(
        ["Which band is Joe in?", "Who leads #1?"],
        {"Which band is Joe in?": hop("Band", 1), "Who leads Band?": hop("Ann", 2)},
        final,
    )
    monkeypatch.setattr(module.workflow, "execute_activity", execute)
    result = await module.DecomposeWorkflow().run(AnswerRequest("Who led the band?"))
    assert [name for name, _ in calls] == [
        "decompose_question",
        "retrieve_answer_evidence",
        "synthesize_answer",
        "retrieve_answer_evidence",
        "synthesize_answer",
        "synthesize_answer",
        "record_answer_result",
    ]
    assert [q for name, q in calls if name == "retrieve_answer_evidence"] == [
        "Which band is Joe in?",
        "Who leads Band?",
    ]
    assert result.short_answer == "Ann"
    assert [(s.query, s.answer) for s in result.search_steps] == [
        ("Which band is Joe in?", "Band"),
        ("Who leads Band?", "Ann"),
    ]
    assert result.model_calls == 4
    assert result.usage == {"prompt_tokens": 270}
    assert result.usage_cost_usd == pytest.approx(0.05)
    assert result.article_candidates.ranked_page_ids == ["1", "2"]
    converter = DataConverter.default
    assert await converter.decode(await converter.encode([result]), [AnswerResult]) == [
        result
    ]


async def test_step_after_an_unanswered_step_is_skipped(monkeypatch):
    abstained = AnswerResult("", "no", abstained=True)
    execute, calls = scripted(
        ["Which band is Joe in?", "Who leads #1?"],
        {"Which band is Joe in?": abstained},
        None,
    )
    monkeypatch.setattr(module.workflow, "execute_activity", execute)
    result = await module.DecomposeWorkflow().run(AnswerRequest("Who led the band?"))
    assert [name for name, _ in calls].count("retrieve_answer_evidence") == 1
    assert result.abstained
    assert result.explanation == "No sub-question could be answered."
    assert result.model_calls == 2


async def test_every_model_call_is_reserved_against_the_budget(monkeypatch):
    final = AnswerResult("Ann", "", [paragraph(1)], usage_cost_usd=0.02)
    execute, calls = scripted(
        ["Who leads the band?"],
        {"Who leads the band?": hop("Ann", 1)},
        final,
        quote=Reservation("model", 10, 0.04),
    )
    monkeypatch.setattr(module.workflow, "execute_activity", execute)
    result = await module.DecomposeWorkflow().run(
        AnswerRequest("Who led the band?", budget_usd=0.06)
    )
    names = [name for name, _ in calls]
    assert names.count("quote_decomposition") == 1
    assert names.count("quote_synthesis") == 2
    # Plan and hop cost 0.01 + 0.02; the final reservation of 0.04 exceeds 0.06.
    assert [e.stage for e in result.budget.entries] == ["decomposition", "synthesis"]
    assert result.budget.stop_reason == "insufficient_budget"
    assert result.abstained


async def test_decompose_activities_run_under_the_reservation():
    from unittest.mock import AsyncMock, Mock

    from temporalio.exceptions import ApplicationError

    from apps.agent.models import DecompositionInput
    from backend.budget import current_reservation
    from backend.llm import ModelProviderError

    reservation = Reservation("model", 10, 0.04)
    seen = []

    async def decompose(data):
        seen.append(current_reservation.get())
        return Decomposition(["q"])

    service = Mock(decompose=decompose, quote=Mock(return_value=reservation))
    activities = module.DecomposeActivities(service)
    data = DecompositionInput("q", reservation=reservation)
    assert await activities.aquote_decomposition(data) == reservation
    assert (await activities.adecompose(data)).sub_questions == ["q"]
    assert seen == [reservation]
    assert current_reservation.get() is None

    service.decompose = AsyncMock(
        side_effect=ModelProviderError("rejected", error_type="AuthenticationError")
    )
    with pytest.raises(ApplicationError) as caught:
        await activities.adecompose(data)
    assert caught.value.non_retryable
    assert caught.value.type == "AuthenticationError"
