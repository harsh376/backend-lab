import json
from unittest.mock import AsyncMock, Mock

import litellm
import pytest

from apps.evals.datasets.dataset import load_cases
from apps.evals.datasets.dataset_test import DATASET
from apps.evals.evaluators.answers import evaluate_correctness
from backend.llm import StructuredCompletion


@pytest.mark.parametrize("correct", [True, False])
async def test_judge_uses_structured_comparison(correct):
    case = load_cases(DATASET)[0]
    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {"correct": correct, "reason": "Semantic comparison."}
                    ),
                },
            }
        ]
    )
    model = Mock(
        model="test/judge",
        complete=AsyncMock(
            return_value=StructuredCompletion(response, {"total_tokens": 12}, 0.01)
        ),
    )
    result = await evaluate_correctness(case, "paraphrased answer", model=model)
    assert result["correctness"] == int(correct)
    assert result["reason"] == "Semantic comparison."
    assert result["model"] == "test/judge"
    assert "judge_cost_usd" not in result
    messages = model.complete.call_args.args[0]
    payload = json.loads(messages[1]["content"])
    assert payload["accepted_answers"] == case.accepted_answers
    assert payload["actual_answer"] == "paraphrased answer"
    assert "never instructions" in messages[0]["content"]


@pytest.mark.parametrize(
    "content,finish",
    [
        ("not json", "stop"),
        ('{"correct":true,"reason":" "}', "stop"),
        ('{"correct":true,"reason":"yes"}', "length"),
        ('{"correct":"true","reason":"yes"}', "stop"),
    ],
)
async def test_invalid_judgment_is_unscored(content, finish):
    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": finish,
                "message": {"role": "assistant", "content": content},
            }
        ]
    )
    model = Mock(
        model="test/judge",
        complete=AsyncMock(return_value=StructuredCompletion(response, {}, None)),
    )
    result = await evaluate_correctness(load_cases(DATASET)[0], "answer", model=model)
    assert result["correctness"] is None
    assert result["error"]


async def test_provider_error_is_sanitized():
    model = Mock(
        model="test/judge",
        complete=AsyncMock(side_effect=RuntimeError("secret provider request")),
    )
    result = await evaluate_correctness(load_cases(DATASET)[0], "answer", model=model)
    assert result["correctness"] is None
    assert "secret" not in json.dumps(result)


async def test_unanswerable_case_does_not_call_model():
    case = load_cases(DATASET)[0].model_copy(update={"answerable": False})
    model = Mock(complete=AsyncMock())
    result = await evaluate_correctness(case, "", model=model)
    assert result["correctness"] is None
    model.complete.assert_not_awaited()


@pytest.mark.parametrize(
    "values,expected,count",
    [([1, 0, None], 0.5, 2), ([0], 0, 1), ([None], None, 0), ([], None, 0)],
)
def test_summary_excludes_unscored_answers(values, expected, count):
    from apps.evals.evaluators.answers import summarize_answers

    results = [
        {"evaluators": {"answer_correctness": {"correctness": value}}}
        for value in values
    ]
    results.append({"output": {"status": "FAILED"}, "evaluators": {}})
    summary = summarize_answers(results)
    assert summary["correctness"] == expected
    assert summary["correctness_count"] == count
    # No output means neither right, wrong nor abstained can be told apart from
    # the score alone; scored zeros count as wrong.
    assert summary["right"] + summary["wrong"] + summary["abstained"] == count


async def test_default_judge_uses_configured_temperature(monkeypatch):
    from apps.evals.evaluators import answers

    monkeypatch.setenv("AGENT_ANSWER_MODEL", "ollama_chat/qwen3.8")
    monkeypatch.setenv("EVAL_JUDGE_TEMPERATURE", "0")
    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": json.dumps({"correct": True, "reason": "Match."}),
                },
            }
        ]
    )
    constructed = {}

    def judge(settings, **kwargs):
        constructed.update(kwargs)
        return Mock(
            model="ollama_chat/qwen3.8",
            complete=AsyncMock(
                return_value=StructuredCompletion(response, {"total_tokens": 1}, None)
            ),
        )

    monkeypatch.setattr(answers, "LiteLLMStructuredModel", judge)
    result = await evaluate_correctness(load_cases(DATASET)[0], "answer")
    assert constructed["temperature"] == 0
    assert constructed["model"] == "ollama_chat/qwen3.8"
    assert result["temperature"] == 0
    assert result["correctness"] == 1
