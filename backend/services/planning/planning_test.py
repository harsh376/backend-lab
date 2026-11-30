import json
from unittest.mock import AsyncMock, Mock

import litellm
import pytest

from backend.config import Settings
from backend.llm import StructuredCompletion
from backend.services.planning.planning import (
    PlanInput,
    PlannedCall,
    PlanningService,
    RejectedPlan,
    fill,
    plan_problem,
    repair,
)


def call(id, tool, text, *depends_on):
    return {"id": id, "tool": tool, "text": text, "depends_on": list(depends_on)}


CHAIN = [
    call("E1", "search", "Which band recorded X?"),
    call("E2", "answer", "Which band recorded X?", "E1"),
    call("E3", "search", "Who was the guitarist in {E2}?", "E2"),
    call("E4", "answer", "Who was the guitarist in {E2}?", "E2", "E3"),
]


def service(content, finish_reason="stop"):
    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ]
    )
    model = Mock(
        provider="fake",
        model="fake/planner",
        complete=AsyncMock(
            return_value=StructuredCompletion(response, {"prompt_tokens": 80}, 0.002)
        ),
    )
    return PlanningService(model=model), model


async def test_valid_plan_is_returned_with_usage():
    planner, model = service(json.dumps({"calls": CHAIN}))
    plan = await planner.plan(PlanInput("Who played guitar?"))
    assert plan.problem is None
    assert [c.id for c in plan.calls] == ["E1", "E2", "E3", "E4"]
    assert plan.calls[3].depends_on == ["E2", "E3"]
    assert (plan.model, plan.usage, plan.usage_cost_usd) == (
        "fake/planner",
        {"prompt_tokens": 80},
        0.002,
    )
    assert model.complete.call_args.kwargs["schema_name"] == "tool_plan"


@pytest.mark.parametrize(
    "content,finish_reason,problem",
    [
        ("not json", "stop", "invalid JSON"),
        (json.dumps({"calls": CHAIN}), "length", "incomplete response"),
        (json.dumps({"calls": []}), "stop", "empty plan"),
    ],
)
async def test_unusable_plan_falls_back_to_the_pipeline(
    content, finish_reason, problem
):
    planner, _ = service(content, finish_reason)
    plan = await planner.plan(PlanInput("Q?"))
    assert plan.problem == problem
    assert plan.response == content
    assert [(c.tool, c.text, c.depends_on) for c in plan.calls] == [
        ("search", "Q?", []),
        ("answer", "Q?", ["E1"]),
    ]


@pytest.mark.parametrize(
    "calls,problem",
    [
        ([call("E2", "search", "q")], "call 1 is not numbered E1"),
        ([call("E1", "answer", "q", "E2")], "E1 depends on E2, not an earlier call"),
        ([call("E1", "answer", "q")], "E1 is an answer that depends on nothing"),
        (
            [call("E1", "search", "q"), call("E2", "search", "more", "E1")],
            "E2 is a search that depends on a search",
        ),
        (
            [
                call("E1", "search", "q"),
                call("E2", "answer", "q", "E1"),
                call("E3", "search", "about {E2}"),
            ],
            "E3 uses a placeholder that is not an answer dependency",
        ),
        ([call("E1", "search", "q")], "the last call is not an answer call"),
        ([call(f"E{n}", "search", "q") for n in range(1, 12)], "more than 10 calls"),
        ([call("E1", "search", " ")], "E1 has no text"),
    ],
)
def test_plan_problems(calls, problem):
    assert plan_problem([PlannedCall(**c) for c in calls]) == problem


def test_an_answer_may_depend_on_answers_it_does_not_quote():
    calls = [
        call("E1", "search", "a"),
        call("E2", "answer", "A?", "E1"),
        call("E3", "answer", "The whole question?", "E1", "E2"),
    ]
    assert plan_problem([PlannedCall(**c) for c in calls]) is None


def test_parallel_branches_are_valid():
    calls = [
        call("E1", "search", "a"),
        call("E2", "search", "b"),
        call("E3", "answer", "A?", "E1"),
        call("E4", "answer", "B?", "E2"),
        call("E5", "search", "{E3} and {E4}", "E3", "E4"),
        call("E6", "answer", "Both?", "E5", "E1"),
    ]
    assert plan_problem([PlannedCall(**c) for c in calls]) is None


def test_fill_substitutes_answers_or_reports_a_gap():
    assert fill("Who led {E2} in {E4}?", {"E2": "Band", "E4": "1990"}) == (
        "Who led Band in 1990?"
    )
    assert fill("Who led {E2}?", {}) is None


def test_planner_uses_its_own_model_setting():
    settings = Settings(
        agent_answer_model="ollama_chat/answer",
        agent_planner_model="openai/planner",
        openai_api_key="test",
    )
    assert PlanningService(settings).model.model == "openai/planner"


def test_repair_adds_quoted_answers_and_drops_self_dependencies():
    calls = [
        PlannedCall(**c)
        for c in [
            call("E1", "search", "a"),
            call("E2", "answer", "A?", "E1", "E2"),
            call("E3", "search", "about {E2}"),
            call("E4", "answer", "{E2} and {E2}?", "E3"),
        ]
    ]
    assert repair(calls) == [
        "E2: removed its dependency on itself",
        "E3: added E2 to depends_on",
        "E4: added E2 to depends_on",
    ]
    assert [c.depends_on for c in calls] == [[], ["E1"], ["E2"], ["E3", "E2"]]
    assert plan_problem(calls) is None


def test_repair_leaves_placeholders_it_cannot_fix():
    calls = [
        PlannedCall(**c)
        for c in [
            call("E1", "search", "a"),
            call("E2", "answer", "about {E1} and {E3}?", "E1"),
            call("E3", "answer", "B?", "E1"),
        ]
    ]
    assert repair(calls) == []
    assert plan_problem(calls) == (
        "E2 uses a placeholder that is not an answer dependency"
    )


async def test_repairs_are_reported_with_the_plan():
    calls = [*CHAIN[:3], call("E4", "answer", "Who in {E2}?", "E3")]
    planner, _ = service(json.dumps({"calls": calls}))
    plan = await planner.plan(PlanInput("Q?"))
    assert plan.problem is None
    assert plan.calls[3].depends_on == ["E3", "E2"]
    assert plan.repairs == ["E4: added E2 to depends_on"]


async def test_the_repair_turn_shows_the_rejected_plan_and_problem():
    planner, model = service(json.dumps({"calls": CHAIN}))
    rejected = RejectedPlan("E3 is a search that depends on a search", "{...}")
    await planner.plan(PlanInput("Q?", rejected=rejected))
    messages = model.complete.call_args.args[0]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[2]["content"] == "{...}"
    assert "E3 is a search that depends on a search" in messages[3]["content"]
    assert model.complete.call_args.kwargs["prompt_version"] == (
        "tool-plan-v4+repair-v1"
    )
    assert len(PlanningService.messages(PlanInput("Q?"))) == 2


def test_planner_has_its_own_output_limit():
    settings = Settings(
        agent_answer_model="ollama_chat/answer",
        agent_answer_max_tokens=1024,
        agent_planner_max_tokens=2048,
    )
    assert PlanningService(settings).model.max_tokens == 2048
