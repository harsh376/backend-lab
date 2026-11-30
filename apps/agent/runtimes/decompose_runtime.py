"""Runtime A: plan sub-questions up front, then search and answer each in order."""

from dataclasses import replace
from datetime import timedelta

from temporalio import activity, workflow

from apps.agent.budget import BudgetStopped, budget_stage
from apps.agent.runtimes.steps import (
    UsageTally,
    finish,
    model_retry_policy,
    new_budget,
    retrieve,
    search_step,
    synthesize,
)

with workflow.unsafe.imports_passed_through():
    from temporalio.exceptions import ApplicationError

    from apps.agent.models import (
        AnswerRequest,
        AnswerResult,
        ArticleEvidence,
        Decomposition,
        DecompositionInput,
        Paragraph,
        SearchStep,
        SynthesisInput,
    )
    from backend.budget import Reservation, current_reservation
    from backend.config import Settings
    from backend.llm import ModelProviderError
    from backend.observability.tracing import observe
    from backend.services.question_decomposition.question_decomposition import (
        QuestionDecompositionService,
        substitute,
    )


@workflow.defn
class DecomposeWorkflow:
    """A fixed plan: the model decomposes once and never revises the plan.

    Each sub-question is searched with earlier answers substituted for its #k
    references, then answered from its own results. A step whose reference is
    unanswered is skipped. The final answer comes from the cited paragraphs.
    """

    @workflow.run
    async def run(self, request: AnswerRequest) -> AnswerResult:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        request.validate()
        budget_report = new_budget(request)
        tally = UsageTally()
        steps: list[SearchStep] = []
        searched: list[ArticleEvidence] = []
        cited: list[Paragraph] = []
        answer = AnswerResult("", "No sub-question could be answered.", abstained=True)
        try:
            plan = await self._plan(request, budget_report, settings)
            tally.add(plan.usage, plan.usage_cost_usd)
            answers: dict[int, str] = {}
            for number, sub_question in enumerate(plan.sub_questions, start=1):
                query = substitute(sub_question, answers)
                if query is None:
                    continue
                evidences = await retrieve(
                    "retrieve_answer_evidence",
                    replace(request, question=query),
                    settings,
                )
                step = search_step(query, evidences)
                steps.append(step)
                searched.extend(evidences)
                hop = await synthesize(
                    self._input(request, query, evidences=evidences),
                    budget_report,
                    settings,
                )
                tally.add(hop.usage, hop.usage_cost_usd)
                if not hop.abstained:
                    answers[number] = step.answer = hop.short_answer
                    for paragraph in hop.citations:
                        if paragraph not in cited:
                            cited.append(paragraph)
            if cited:
                answer = await synthesize(
                    self._input(request, request.question, paragraphs=cited),
                    budget_report,
                    settings,
                )
                tally.add(answer.usage, answer.usage_cost_usd)
        except BudgetStopped:
            pass
        answer.search_steps = steps
        answer.model_calls = tally.calls
        answer.usage = tally.usage
        answer.usage_cost_usd = tally.usage_cost_usd
        return await finish(answer, budget_report, request, searched)

    @staticmethod
    def _input(request: AnswerRequest, question: str, **evidence) -> SynthesisInput:
        return SynthesisInput(
            question=question,
            trace_context=request.trace_context,
            session_id=request.session_id,
            **evidence,
        )

    @staticmethod
    async def _plan(request, budget_report, settings) -> Decomposition:
        data = DecompositionInput(
            request.question, request.trace_context, request.session_id
        )
        async with budget_stage(
            budget_report, "decomposition", data, settings=settings
        ) as stage:
            plan = await workflow.execute_activity(
                "decompose_question",
                data,
                result_type=Decomposition,
                start_to_close_timeout=timedelta(
                    seconds=settings.timeout_model_activity_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=settings.timeout_model_activity_total_seconds
                ),
                retry_policy=model_retry_policy(budget_report, settings),
            )
            stage.record_cost(plan.usage_cost_usd)
        return plan


class DecomposeActivities:
    def __init__(self, decomposition_service: QuestionDecompositionService):
        self.decomposition_service = decomposition_service

    @activity.defn(name="quote_decomposition")
    @observe()
    async def aquote_decomposition(self, data: DecompositionInput) -> Reservation:
        return self.decomposition_service.quote(data)

    @activity.defn(name="decompose_question")
    @observe()
    async def adecompose(self, data: DecompositionInput) -> Decomposition:
        token = current_reservation.set(data.reservation)
        try:
            return await self.decomposition_service.decompose(data)
        except ModelProviderError as error:
            raise ApplicationError(
                str(error), type=error.error_type, non_retryable=True
            ) from None
        finally:
            current_reservation.reset(token)
