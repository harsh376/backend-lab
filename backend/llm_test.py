"""Verify adapters accept a model without constructing a provider client."""

import json
from unittest.mock import AsyncMock, Mock

import litellm
import pytest

from backend.llm import LiteLLMStructuredModel, StructuredCompletion
from backend.services.answer_synthesis.answer_synthesis import (
    FullArticleSynthesisService,
    Paragraph,
    SynthesisInput,
)


async def test_injected_model():
    paragraph = Paragraph("v:1:0", "v", "1", 0, "Magazine", "It began in 1844.")
    content = {
        "short_answer": "1844",
        "explanation": "It began in 1844.",
        "citation_ids": [paragraph.paragraph_ref],
        "abstained": False,
    }
    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(content)},
            }
        ]
    )
    model = Mock(
        provider="fake",
        model="fake/model",
        complete=AsyncMock(
            return_value=StructuredCompletion(response, {"total_tokens": 10}, 0.001)
        ),
    )
    adapter = FullArticleSynthesisService(model=model)
    result = await adapter.synthesize(SynthesisInput("When?", [paragraph]))
    assert result.short_answer == "1844"
    assert adapter.model is model
    assert not isinstance(adapter, LiteLLMStructuredModel)
    assert result.provider == "fake"
    assert result.model == "fake/model"
    assert result.usage == {"total_tokens": 10}
    assert result.usage_cost_usd == 0.001
    model.complete.assert_awaited_once()
    assert model.complete.call_args.kwargs["schema_name"] == "evidence_answer"


async def test_ollama_translation_without_cloud_credentials(monkeypatch):
    import httpx
    from pydantic import BaseModel

    from backend.config import Settings

    class Answer(BaseModel):
        answer: str

    async def send(client, request, **kwargs):
        assert str(request.url) == "http://localhost:11434/api/chat"
        assert request.extensions["timeout"]["read"] == 180
        body = json.loads(request.content)
        assert body["model"] == "qwen3.8"
        assert body["format"] == Answer.model_json_schema()
        assert body["think"] is False
        assert body["stream"] is False
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            request=request,
            json={
                "model": "qwen3.8",
                "created_at": "2026-10-15T12:00:00Z",
                "message": {"role": "assistant", "content": '{"answer":"1844"}'},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 10,
                "eval_count": 5,
                "load_duration": 12_400_000,
                "prompt_eval_duration": 2_000_000_000,
                "eval_duration": 6_500_000_000,
                "total_duration": 8_600_000_000,
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    model = LiteLLMStructuredModel(
        Settings(
            _env_file=None,
            agent_answer_model="ollama_chat/qwen3.8",
            timeout_model_request_seconds=180,
            openai_api_key=None,
            anthropic_api_key=None,
        )
    )
    result = await model.complete(
        [{"role": "user", "content": "When?"}],
        response_schema=Answer,
        schema_name="answer",
        prompt_version="test",
        observation_name="test",
    )
    assert json.loads(result.response.choices[0].message.content) == {"answer": "1844"}
    assert result.usage["total_tokens"] == 15
    assert result.timing["load_ms"] == 12
    assert result.timing["prefill_ms"] == 2000
    assert result.timing["decode_ms"] == 6500
    assert result.timing["server_total_ms"] == 8600
    assert result.timing["prefill_tokens"] == 10
    assert result.timing["decode_tokens"] == 5
    assert result.timing["prompt_tokens_estimate"] > 0
    assert "wall_ms" in result.timing


@pytest.mark.parametrize("temperature", [None, 0.0])
async def test_temperature_is_sent_only_when_configured(monkeypatch, temperature):
    from pydantic import BaseModel

    from backend.config import Settings

    class Answer(BaseModel):
        answer: str

    response = litellm.ModelResponse(
        choices=[
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"answer":"1844"}'},
            }
        ],
        usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    )
    acompletion = AsyncMock(return_value=response)
    monkeypatch.setattr(litellm, "acompletion", acompletion)
    model = LiteLLMStructuredModel(
        Settings(_env_file=None, agent_answer_model="ollama_chat/qwen3.8"),
        temperature=temperature,
    )
    await model.complete(
        [{"role": "user", "content": "When?"}],
        response_schema=Answer,
        schema_name="answer",
        prompt_version="test",
        observation_name="test",
    )
    kwargs = acompletion.call_args.kwargs
    if temperature is None:
        assert "temperature" not in kwargs
    else:
        assert kwargs["temperature"] == temperature


def test_ollama_timing_tolerates_missing_fields():
    from backend.llm import ollama_timing

    assert ollama_timing(None) == {}
    assert ollama_timing("not json") == {}
    assert ollama_timing("[]") == {}
    # A fully cached prompt can come back without prompt_eval_count.
    assert ollama_timing('{"eval_count": 3, "eval_duration": 1500000}') == {
        "decode_tokens": 3,
        "decode_ms": 2,
    }


async def test_timing_is_recorded_on_the_generation(monkeypatch):
    from contextlib import contextmanager

    import httpx
    from pydantic import BaseModel

    from backend.config import Settings

    class Answer(BaseModel):
        answer: str

    async def send(client, request, **kwargs):
        return httpx.Response(
            200,
            request=request,
            json={
                "model": "qwen3.8",
                "message": {"role": "assistant", "content": '{"answer":"x"}'},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 4,
                "prompt_eval_duration": 3_000_000,
                "eval_count": 2,
                "eval_duration": 5_000_000,
            },
        )

    generation = Mock()

    @contextmanager
    def observation(*args, **kwargs):
        yield generation

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    model = LiteLLMStructuredModel(
        Settings(_env_file=None, agent_answer_model="ollama_chat/qwen3.8"),
        observation_factory=observation,
    )
    await model.complete(
        [{"role": "user", "content": "When?"}],
        response_schema=Answer,
        schema_name="answer",
        prompt_version="test",
        observation_name="test",
    )
    metadata = generation.update.call_args.kwargs["metadata"]
    assert metadata["timing"]["prefill_ms"] == 3
    assert metadata["timing"]["decode_ms"] == 5
