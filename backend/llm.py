"""Composable structured-output model client and provider accounting."""

import asyncio
import json
import math
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass, field
from typing import Protocol

import litellm
from pydantic import BaseModel

from backend.budget import Reservation, current_reservation
from backend.config import Settings

# Ollama's /api/chat timing fields (nanoseconds) and the names we keep them
# under (milliseconds). LiteLLM's ollama_chat adapter reads only the counts.
OLLAMA_DURATIONS = {
    "load_duration": "load_ms",
    "prompt_eval_duration": "prefill_ms",
    "eval_duration": "decode_ms",
    "total_duration": "server_total_ms",
}
OLLAMA_COUNTS = {"prompt_eval_count": "prefill_tokens", "eval_count": "decode_tokens"}


@dataclass
class StructuredCompletion:
    response: litellm.ModelResponse
    usage: dict[str, int]
    usage_cost_usd: float | None
    # Where the call's time went, in ms, plus the token counts behind it:
    # wall_ms for every provider; for ollama_chat also load_ms, prefill_ms,
    # decode_ms, server_total_ms, prefill_tokens, decode_tokens and
    # prompt_tokens_estimate. Ollama reuses a cached prompt prefix and counts
    # only the tokens it evaluated, so prefill_tokens well below
    # prompt_tokens_estimate is a cache hit.
    timing: dict[str, int] = field(default_factory=dict)


def ollama_timing(raw_response: str | None) -> dict[str, int]:
    """Timing fields from an Ollama /api/chat body; {} if it has none."""
    try:
        body = json.loads(raw_response or "")
    except (TypeError, ValueError):
        return {}
    if not isinstance(body, dict):
        return {}
    timing = {
        name: round(value / 1_000_000)
        for field_name, name in OLLAMA_DURATIONS.items()
        if isinstance(value := body.get(field_name), int)
    }
    timing.update(
        (name, value)
        for field_name, name in OLLAMA_COUNTS.items()
        if isinstance(value := body.get(field_name), int)
    )
    return timing


class _RawResponseCapture:
    """A per-call LiteLLM logger_fn that keeps the provider's raw body.

    LiteLLM calls logger_fn synchronously, before and after the HTTP call, with
    the call's details; after it they hold original_response, the body as the
    provider sent it. The ollama_chat adapter drops Ollama's timing fields when
    it builds the ModelResponse, so this is where they survive.
    """

    def __init__(self) -> None:
        self.raw: str | None = None

    def __call__(self, details: dict) -> None:
        if details.get("log_event_type") == "post_api_call":
            raw = details.get("original_response")
            if isinstance(raw, str):
                self.raw = raw


class StructuredModel(Protocol):
    provider: str
    model: str

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        response_schema: type[BaseModel],
        schema_name: str,
        prompt_version: str,
        observation_name: str,
    ) -> StructuredCompletion: ...


class ModelProviderError(Exception):
    """A sanitized provider rejection that the caller should not retry."""

    def __init__(self, message: str, *, error_type: str):
        super().__init__(message)
        self.error_type = error_type


def no_observation(*args, **kwargs):
    return nullcontext()


class LiteLLMStructuredModel:
    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        model_setting: str = "AGENT_ANSWER_MODEL",
        observation_factory: Callable[..., AbstractContextManager] = no_observation,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ):
        self._observation = observation_factory
        # None keeps the provider's default sampling.
        self.temperature = temperature
        self.model = model or settings.agent_answer_model
        self.provider, separator, model_name = self.model.partition("/")
        if (
            separator != "/"
            or not model_name
            or self.provider not in {"openai", "anthropic", "ollama_chat"}
        ):
            raise ValueError(
                f"{model_setting} must be openai/<model>, anthropic/<model>, "
                "or ollama_chat/<model>."
            )
        if self.provider == "ollama_chat":
            self._provider_options = {
                "api_base": settings.ollama_api_base,
                "reasoning_effort": "none",
            }
        else:
            key = {
                "openai": settings.openai_api_key,
                "anthropic": settings.anthropic_api_key,
            }[self.provider]
            if key is None or not key.get_secret_value().strip():
                raise ValueError(
                    f"Missing {self.provider.upper()}_API_KEY for answer model."
                )
            self._provider_options = {"api_key": key.get_secret_value()}
        self.max_tokens = max_tokens or settings.agent_answer_max_tokens
        self.timeout = settings.timeout_model_request_seconds

    @property
    def _sampling_options(self) -> dict[str, float]:
        if self.temperature is None:
            return {}
        return {"temperature": self.temperature}

    def quote(self, messages, response_schema) -> Reservation:
        # UTF-8 bytes plus schema and framing allowance deliberately overestimate
        # input tokens. This is a pricing estimate, not a provider billing cap.
        payload = json.dumps(messages) + json.dumps(response_schema.model_json_schema())
        return self.quote_input_tokens(len(payload.encode("utf-8")) + 1024)

    def quote_input_tokens(self, input_tokens: int) -> Reservation:
        """Price input_tokens of prompt plus a full max_tokens response."""
        try:
            costs = litellm.cost_per_token(
                model=self.model,
                prompt_tokens=input_tokens,
                completion_tokens=self.max_tokens,
            )
            amount = math.fsum(costs)
            if not math.isfinite(amount) or amount < 0:
                raise ValueError("invalid price")
        except Exception:
            raise ModelProviderError(
                "Cannot reserve budget: model pricing is unavailable.",
                error_type="UnknownModelPricing",
            ) from None
        return Reservation(self.model, self.max_tokens, amount)

    def _record_request(self, generation) -> None:
        if generation is not None:
            generation.update(
                model=self.model,
                model_parameters={
                    "max_tokens": self.max_tokens,
                    "timeout": self.timeout,
                    "num_retries": 0,
                    **self._sampling_options,
                },
            )

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        response_schema: type[BaseModel],
        schema_name: str,
        prompt_version: str,
        observation_name: str,
    ) -> StructuredCompletion:
        reservation = current_reservation.get()
        if reservation is not None:
            quote = self.quote(messages, response_schema)
            if (
                quote.model != reservation.model
                or quote.max_tokens != reservation.max_tokens
                or quote.reserved_cost_usd > reservation.reserved_cost_usd
            ):
                raise ModelProviderError(
                    "Model configuration or price changed after budget reservation.",
                    error_type="ReservationChanged",
                )
        with self._observation(
            observation_name,
            as_type="generation",
            input=messages,
            metadata={"prompt_version": prompt_version},
        ) as generation:
            self._record_request(generation)
            capture = _RawResponseCapture()
            response = await self._complete(
                messages, response_schema, schema_name, capture
            )
            usage, cost = self._usage_and_cost(response)
            timing = await self._timing(response, capture, messages)
            self._record_response(
                generation, response, usage, cost, prompt_version, timing
            )
            return StructuredCompletion(response, usage, cost, timing)

    async def _timing(
        self,
        response: litellm.ModelResponse,
        capture: _RawResponseCapture,
        messages: list[dict[str, str]],
    ) -> dict[str, int]:
        timing = {}
        wall_ms = getattr(response, "_hidden_params", {}).get("_response_ms")
        if isinstance(wall_ms, (int, float)):
            timing["wall_ms"] = round(wall_ms)
        if self.provider == "ollama_chat":
            timing.update(ollama_timing(capture.raw))
            # The whole prompt, to compare with prefill_tokens. LiteLLM counts
            # with its default tokenizer for Qwen, so this is close, not exact.
            with suppress(Exception):
                timing["prompt_tokens_estimate"] = await asyncio.to_thread(
                    litellm.token_counter, model=self.model, messages=messages
                )
        return timing

    async def _complete(
        self,
        messages: list[dict[str, str]],
        response_schema: type[BaseModel],
        schema_name: str,
        logger_fn: Callable[[dict], None] | None = None,
    ) -> litellm.ModelResponse:
        try:
            response = await litellm.acompletion(
                model=self.model,
                logger_fn=logger_fn,
                **self._provider_options,
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "strict": True,
                        "schema": response_schema.model_json_schema(),
                    },
                },
                max_tokens=self.max_tokens,
                **self._sampling_options,
                timeout=self.timeout,
                num_retries=0,
                caching=False,
                stream=False,
            )
        except (
            litellm.AuthenticationError,
            litellm.BadRequestError,
            litellm.PermissionDeniedError,
            litellm.NotFoundError,
        ) as error:
            # Configuration errors do not improve by repeating a paid activity.
            # Do not put SDK exception messages (which may contain requests)
            # or credentials into Temporal failure histories.
            raise ModelProviderError(
                "Model provider rejected the request; check credentials, "
                "model access and structured-output support.",
                error_type=type(error).__name__,
            ) from None
        if not isinstance(response, litellm.ModelResponse):
            raise ModelProviderError(
                "Expected a non-streaming model response.",
                error_type="UnexpectedResponseType",
            )
        return response

    @staticmethod
    def _usage_and_cost(
        response: litellm.ModelResponse,
    ) -> tuple[dict[str, int], float | None]:
        usage = {}
        if response.usage is not None:
            usage = {
                name: value
                for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                if isinstance(value := getattr(response.usage, name, None), int)
            }
        try:
            cost = (
                litellm.completion_cost(completion_response=response) if usage else None
            )
        except Exception:
            # New model pricing may be absent from LiteLLM's catalog.
            cost = None
        return usage, cost

    def _record_response(
        self,
        generation,
        response: litellm.ModelResponse,
        usage: dict[str, int],
        cost: float | None,
        prompt_version: str,
        timing: dict[str, int] | None = None,
    ) -> None:
        if not response.choices:
            return
        choice = response.choices[0]
        content = choice.message.content
        if generation is not None:
            generation.update(
                output=content,
                usage_details={
                    label: usage[name]
                    for name, label in (
                        ("prompt_tokens", "input"),
                        ("completion_tokens", "output"),
                    )
                    if name in usage
                }
                if usage
                else None,
                cost_details={"total": cost} if cost is not None else None,
                metadata={
                    "prompt_version": prompt_version,
                    "response_model": response.model,
                    "response_id": response.id,
                    "finish_reason": choice.finish_reason,
                    **({"timing": timing} if timing else {}),
                },
            )
