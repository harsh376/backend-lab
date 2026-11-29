from collections.abc import Mapping

from temporalio import activity
from temporalio.exceptions import ApplicationError

from apps.mcp.agent.models import (
    AnswerRequest,
    AnswerResult,
    ArticleEvidence,
    FinalAnswerInput,
    FinalAnswerOutput,
    FinalBudgetOutput,
    FinalSynthesisOutput,
    SynthesisInput,
)
from apps.mcp.telemetry import observe
from backend.budget import Reservation, current_reservation
from backend.llm import ModelProviderError
from backend.services.answer_synthesis.answer_synthesis import (
    AnswerSynthesisService,
)
from backend.services.evidence import EvidenceService


class AnswerActivities:
    def __init__(
        self,
        evidence_services: Mapping[str, EvidenceService],
        synthesis_service: AnswerSynthesisService,
    ):
        self.evidence_services = evidence_services
        self.synthesis_service = synthesis_service

    @activity.defn(name="retrieve_answer_evidence")
    @observe(as_type="retriever")
    async def aretrieve(self, request: AnswerRequest) -> list[ArticleEvidence]:
        request.validate()
        service = self.evidence_services[request.corpus]
        if request.gold_paragraphs is not None:
            return await service.agold_evidences(
                [tuple(pair) for pair in request.gold_paragraphs]
            )
        return await service.asearch_evidences(request.question, request.limit)

    @activity.defn(name="quote_synthesis")
    @observe()
    async def aquote_synthesis(self, data: SynthesisInput) -> Reservation:
        return await self.synthesis_service.quote(data)

    @activity.defn(name="synthesize_answer")
    @observe()
    async def agenerate(self, data: SynthesisInput) -> AnswerResult:
        token = current_reservation.set(data.reservation)
        try:
            return await self.synthesis_service.synthesize(data)
        except ModelProviderError as error:
            raise ApplicationError(
                str(error), type=error.error_type, non_retryable=True
            ) from None
        finally:
            current_reservation.reset(token)

    @activity.defn(name="record_answer_result")
    @observe()
    async def arecord_result(self, data: FinalAnswerInput) -> FinalAnswerOutput:
        answer = data.answer
        budget = answer.budget
        return FinalAnswerOutput(
            short_answer=answer.short_answer,
            explanation=answer.explanation,
            citations=answer.citations,
            abstained=answer.abstained,
            synthesis=FinalSynthesisOutput(
                provider=answer.provider,
                model=answer.model,
                usage=answer.usage,
                usage_cost_usd=answer.usage_cost_usd,
            ),
            total_cost_usd=answer.usage_cost_usd,
            budget=(
                FinalBudgetOutput(
                    limit_usd=budget.limit_usd,
                    entries=budget.entries,
                    stop_reason=budget.stop_reason,
                    committed_usd=budget.committed_usd,
                    overrun_usd=budget.overrun_usd,
                )
                if budget is not None
                else None
            ),
        )
