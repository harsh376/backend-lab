import json
from unittest.mock import AsyncMock, Mock

import litellm
import pytest

from backend.llm import StructuredCompletion
from backend.services.question_decomposition.question_decomposition import (
    MAX_SUB_QUESTIONS,
    DecompositionInput,
    QuestionDecompositionService,
    substitute,
    valid_plan,
)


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
        model="fake/model",
        complete=AsyncMock(
            return_value=StructuredCompletion(response, {"prompt_tokens": 50}, 0.001)
        ),
    )
    return QuestionDecompositionService(model=model), model


async def test_plan_is_returned_with_usage():
    plan = ["Which band recorded X?", "Who was the guitarist in #1?"]
    decomposer, model = service(json.dumps({"sub_questions": plan}))
    result = await decomposer.decompose(DecompositionInput("Who played guitar?"))
    assert result.sub_questions == plan
    assert not result.fallback
    assert result.usage == {"prompt_tokens": 50}
    assert result.usage_cost_usd == 0.001
    assert model.complete.call_args.kwargs["schema_name"] == "question_decomposition"
    sent = json.loads(model.complete.call_args.args[0][1]["content"])
    assert sent == {"question": "Who played guitar?"}


@pytest.mark.parametrize(
    "content,finish_reason",
    [
        ("not json", "stop"),
        (json.dumps({"sub_questions": []}), "stop"),
        (json.dumps({"sub_questions": ["Who is in #2?", "Which band?"]}), "stop"),
        (json.dumps({"sub_questions": ["Which band?"]}), "length"),
    ],
)
async def test_unusable_plan_falls_back_to_the_question(content, finish_reason):
    decomposer, _ = service(content, finish_reason)
    result = await decomposer.decompose(DecompositionInput("Q?"))
    assert result.sub_questions == ["Q?"]
    assert result.fallback


async def test_plan_is_trimmed_and_capped():
    plan = [" a ", "", *[f"q{n} #1" for n in range(10)]]
    decomposer, _ = service(json.dumps({"sub_questions": plan}))
    result = await decomposer.decompose(DecompositionInput("Q?"))
    assert len(result.sub_questions) == MAX_SUB_QUESTIONS
    assert result.sub_questions[0] == "a"


def test_references_must_point_backwards():
    assert valid_plan(["A?", "B of #1?", "C of #1 and #2?"])
    assert not valid_plan(["A of #1?"])
    assert not valid_plan(["A?", "B of #0?"])
    assert not valid_plan([])


def test_substitute_fills_answers_or_reports_a_gap():
    assert substitute("Who led #1 in #2?", {1: "Band", 2: "1990"}) == (
        "Who led Band in 1990?"
    )
    assert substitute("Who led #1?", {}) is None
    assert substitute("Which band?", {}) == "Which band?"
