import asyncio

import pytest
from temporalio.converter import DataConverter

from apps.agent.models import (
    AnswerRequest,
    AnswerResult,
    ArticleEvidence,
    Finding,
    Paragraph,
    PlanInput,
    ToolPlan,
)
from apps.agent.runtimes import plan_execute_runtime as module
from backend.budget import Reservation
from backend.services.planning.planning import PlannedCall, RejectedPlan


def paragraph(n):
    return Paragraph(f"v:{n}:0", "v", str(n), 0, f"T{n}", f"text {n}")


class Fake:
    """Fake activities. A search returns one article named after its query;
    an answer call returns the result keyed by its filled question."""

    def __init__(
        self, calls, answers, *, problem=None, quote=None, fail=None, plans=None
    ):
        self.calls, self.answers = calls, answers
        self.problem, self.quote, self.fail = problem, quote, fail
        # Plans returned in turn; by default every plan call returns calls.
        self.plans = plans
        self.plan_inputs = []
        self.log = []  # (activity, question)
        self.answer_inputs = {}  # question -> SynthesisInput
        self.active = self.peak = 0

    async def execute(self, name, data, **kwargs):
        self.log.append((name, getattr(data, "question", None)))
        if name == "plan_tool_calls":
            self.plan_inputs.append(data)
            if self.plans is not None:
                return self.plans.pop(0)
            return ToolPlan(
                self.calls,
                usage={"prompt_tokens": 10},
                usage_cost_usd=0.01,
                problem=self.problem,
            )
        if name.startswith("quote_"):
            return self.quote
        if name == "retrieve_answer_evidence":
            if self.fail and data.question in self.fail:
                raise self.fail[data.question]
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0)
            self.active -= 1
            return [ArticleEvidence(data.question, "v", data.question, "T", ["x"])]
        if name == "synthesize_answer":
            self.answer_inputs[data.question] = data
            return self.answers[data.question]
        if name == "record_answer_result":
            return None
        raise AssertionError(name)

    def searches(self):
        return [q for name, q in self.log if name == "retrieve_answer_evidence"]


async def run(monkeypatch, fake, question="Who led it?", **request):
    monkeypatch.setattr(module.workflow, "execute_activity", fake.execute)
    return await module.PlanExecuteWorkflow().run(AnswerRequest(question, **request))


def hop(text, n, cost=0.02):
    return AnswerResult(
        text, "", [paragraph(n)], usage={"prompt_tokens": 100}, usage_cost_usd=cost
    )


ABSTAIN = AnswerResult("", "no", abstained=True)
CHAIN = [
    PlannedCall("E1", "search", "Which band is Joe in?"),
    PlannedCall("E2", "answer", "Which band is Joe in?", ["E1"]),
    PlannedCall("E3", "search", "Who leads {E2}?", ["E2"]),
    PlannedCall("E4", "answer", "Who leads {E2}?", ["E2", "E3"]),
]
# The last call asks the run's question ("Who led it?"), not its planned text.
CHAIN_ANSWERS = {
    "Which band is Joe in?": hop("Band", 1),
    "Who led it?": hop("Ann", 2),
}
BRANCHES = [
    PlannedCall("E1", "search", "Where is Logan?"),
    PlannedCall("E2", "search", "Where is The Ozarks set?"),
    PlannedCall("E3", "answer", "Where is Logan?", ["E1"]),
    PlannedCall("E4", "answer", "Where is The Ozarks set?", ["E2"]),
    PlannedCall("E5", "answer", "Which country has {E3} and {E4}?", ["E3", "E4"]),
]
BRANCH_ANSWERS = {
    "Where is Logan?": hop("Utah", 1),
    "Where is The Ozarks set?": hop("Missouri", 2),
    "Where?": hop("USA", 3),
}


async def test_the_last_answer_call_is_the_runs_answer(monkeypatch):
    fake = Fake(CHAIN, CHAIN_ANSWERS)
    result = await run(monkeypatch, fake)
    assert fake.searches() == ["Which band is Joe in?", "Who leads Band?"]
    assert result.short_answer == "Ann"
    assert [c["id"] for c in result.plan] == ["E1", "E2", "E3", "E4"]
    assert result.citations == [paragraph(2)]
    assert [(s.query, s.answer) for s in result.search_steps] == [
        ("Which band is Joe in?", "Band"),
        ("Who leads Band?", "Ann"),
    ]
    # Plan plus two answer calls; no separate final synthesis.
    assert result.model_calls == 3
    assert result.usage == {"prompt_tokens": 210}
    assert result.usage_cost_usd == pytest.approx(0.05)
    assert result.stop_reason is None
    converter = DataConverter.default
    assert await converter.decode(await converter.encode([result]), [AnswerResult]) == [
        result
    ]


async def test_an_answer_call_sees_its_answer_dependencies(monkeypatch):
    fake = Fake(CHAIN, CHAIN_ANSWERS)
    await run(monkeypatch, fake)
    final = fake.answer_inputs["Who led it?"]
    assert final.findings == [Finding("Which band is Joe in?", "Band")]
    # Its own search's paragraphs, then the paragraphs E2 cited.
    assert [p.paragraph_ref for p in final.paragraphs] == [
        "v:Who leads Band?:0",
        "v:1:0",
    ]
    assert fake.answer_inputs["Which band is Joe in?"].findings == []


async def test_branches_run_in_parallel_and_are_combined(monkeypatch):
    fake = Fake(BRANCHES, BRANCH_ANSWERS)
    result = await run(monkeypatch, fake, "Where?")
    assert fake.peak == 2
    assert result.short_answer == "USA"
    combine = fake.answer_inputs["Where?"]
    assert combine.findings == [
        Finding("Where is Logan?", "Utah"),
        Finding("Where is The Ozarks set?", "Missouri"),
    ]
    assert [p.paragraph_ref for p in combine.paragraphs] == ["v:1:0", "v:2:0"]


async def test_an_abstained_step_skips_everything_after_it(monkeypatch):
    fake = Fake(CHAIN, {"Which band is Joe in?": ABSTAIN})
    result = await run(monkeypatch, fake)
    assert fake.searches() == ["Which band is Joe in?"]
    assert result.abstained
    assert result.explanation == "The plan's final answer call did not run."
    assert result.model_calls == 2


async def test_an_abstained_final_call_gives_a_cited_partial_answer(monkeypatch):
    fake = Fake(CHAIN, {**CHAIN_ANSWERS, "Who led it?": ABSTAIN})
    result = await run(monkeypatch, fake)
    assert not result.abstained
    assert result.partial
    assert result.short_answer == "Band"
    assert result.citations == [paragraph(1)]
    assert result.explanation == (
        "Partial answer. Established: Which band is Joe in? → Band. Not answered: no"
    )
    assert result.model_calls == 3


async def test_a_budget_stop_keeps_the_hops_already_answered(monkeypatch):
    fake = Fake(CHAIN, CHAIN_ANSWERS, quote=Reservation("model", 10, 0.04))
    result = await run(monkeypatch, fake, budget_usd=0.05)
    assert result.budget.stop_reason == "insufficient_budget"
    assert result.partial
    assert result.short_answer == "Band"
    assert result.citations == [paragraph(1)]
    assert result.explanation.endswith(
        "Budget enforcement stopped the run: insufficient_budget"
    )


async def test_a_budget_stop_before_any_answer_still_abstains(monkeypatch):
    fake = Fake(CHAIN, CHAIN_ANSWERS, quote=Reservation("model", 10, 0.04))
    # The plan settles at 0.01, so the first hop's 0.04 reservation does not fit.
    result = await run(monkeypatch, fake, budget_usd=0.045)
    assert result.abstained
    assert not result.partial
    assert result.short_answer == ""


FALLBACK = [
    PlannedCall("E1", "search", "Who led it?"),
    PlannedCall("E2", "answer", "Who led it?", ["E1"]),
]


async def test_fallback_plan_is_recorded_as_the_stop_reason(monkeypatch):
    fake = Fake(FALLBACK, {"Who led it?": hop("Ann", 1)}, problem="invalid JSON")
    result = await run(monkeypatch, fake)
    # The repair turn failed too, so the fallback ran.
    assert len(fake.plan_inputs) == 2
    assert result.stop_reason == "plan_fallback: invalid JSON"
    assert result.short_answer == "Ann"
    assert [r["problem"] for r in result.rejected_plans] == ["invalid JSON"] * 2


async def test_a_rejected_plan_gets_one_repair_turn(monkeypatch):
    plans = [
        ToolPlan(
            FALLBACK,
            usage={"prompt_tokens": 10},
            usage_cost_usd=0.01,
            problem="the last call is not an answer call",
            response="{bad}",
        ),
        ToolPlan(
            CHAIN,
            usage={"prompt_tokens": 20},
            usage_cost_usd=0.02,
            repairs=["E4: added E2 to depends_on"],
        ),
    ]
    # Fresh answers: the run's final AnswerResult is updated in place.
    answers = {"Which band is Joe in?": hop("Band", 1), "Who led it?": hop("Ann", 2)}
    fake = Fake(CHAIN, answers, plans=plans)
    result = await run(monkeypatch, fake)
    assert fake.plan_inputs[0].rejected is None
    assert fake.plan_inputs[1].rejected == RejectedPlan(
        "the last call is not an answer call", "{bad}"
    )
    assert result.short_answer == "Ann"
    assert result.stop_reason is None
    assert result.rejected_plans == [
        {"problem": "the last call is not an answer call", "response": "{bad}"}
    ]
    assert result.plan_repairs == ["E4: added E2 to depends_on"]
    # Two plan calls and two answer calls.
    assert result.model_calls == 4
    assert result.usage == {"prompt_tokens": 230}


async def test_parallel_model_calls_each_settle_their_own_reservation(monkeypatch):
    answers = {
        "Where is Logan?": hop("Utah", 1, cost=0.01),
        "Where is The Ozarks set?": hop("Missouri", 2, cost=0.03),
        "Where?": hop("USA", 3, cost=0.02),
    }
    fake = Fake(BRANCHES, answers, quote=Reservation("model", 10, 0.04))
    result = await run(monkeypatch, fake, "Where?", budget_usd=1.0)
    entries = result.budget.entries
    assert [e.stage for e in entries] == ["plan", "synthesis", "synthesis", "synthesis"]
    assert sorted(e.usage_cost_usd for e in entries[1:3]) == [0.01, 0.03]
    assert all(e.status == "reconciled" for e in entries)
    assert result.budget.committed_usd == pytest.approx(0.07)


def activity_error(name):
    from temporalio.exceptions import ActivityError

    return ActivityError(
        "failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type=name,
        activity_id="1",
        retry_state=None,
    )


async def test_a_failed_tool_call_skips_only_its_branch(monkeypatch):
    calls = [*BRANCHES[:4], PlannedCall("E5", "answer", "Where is {E3}?", ["E3"])]
    answers = {**BRANCH_ANSWERS, "Where?": hop("USA", 3)}
    error = activity_error("retrieve_answer_evidence")
    fake = Fake(calls, answers, fail={"Where is The Ozarks set?": error})
    result = await run(monkeypatch, fake, "Where?")
    assert result.short_answer == "USA"
    assert result.stop_reason == "tool_failed: E2 search"
    assert [s.query for s in result.search_steps] == ["Where is Logan?"]
    assert "Where is The Ozarks set?" not in fake.answer_inputs


async def test_an_unexpected_error_still_fails_the_run(monkeypatch):
    fake = Fake(CHAIN, CHAIN_ANSWERS, fail={"Which band is Joe in?": ValueError("bug")})
    with pytest.raises(ValueError, match="bug"):
        await run(monkeypatch, fake)


async def test_plan_activities_run_under_the_reservation():
    from unittest.mock import AsyncMock, Mock

    from temporalio.exceptions import ApplicationError

    from backend.budget import current_reservation
    from backend.llm import ModelProviderError

    reservation = Reservation("model", 10, 0.04)
    seen = []

    async def plan(data):
        seen.append(current_reservation.get())
        return ToolPlan(CHAIN)

    service = Mock(plan=plan, quote=Mock(return_value=reservation))
    activities = module.PlanExecuteActivities(service)
    data = PlanInput("q", reservation=reservation)
    assert await activities.aquote_plan(data) == reservation
    assert (await activities.aplan(data)).calls == CHAIN
    assert seen == [reservation]
    assert current_reservation.get() is None
    service.plan = AsyncMock(
        side_effect=ModelProviderError("rejected", error_type="AuthenticationError")
    )
    with pytest.raises(ApplicationError) as caught:
        await activities.aplan(data)
    assert caught.value.non_retryable


async def test_the_last_call_asks_the_original_question(monkeypatch):
    calls = [
        PlannedCall("E1", "search", "Which band is Joe in?"),
        PlannedCall("E2", "answer", "Which band is Joe in?", ["E1"]),
        # Planned text drops "founding"; the run asks the question as written.
        PlannedCall("E3", "answer", "Who leads {E2}?", ["E1", "E2"]),
    ]
    fake = Fake(
        calls,
        {"Which band is Joe in?": hop("Band", 1), "Who founded it?": hop("Ann", 2)},
    )
    result = await run(monkeypatch, fake, "Who founded it?")
    assert result.short_answer == "Ann"
    assert "Who leads Band?" not in fake.answer_inputs
    assert fake.answer_inputs["Who founded it?"].findings == [
        Finding("Which band is Joe in?", "Band")
    ]
