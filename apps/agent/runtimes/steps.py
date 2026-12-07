"""Steps shared by the answer runtimes, and the activities behind them.

Each runtime is its own workflow. The helpers here only schedule activities,
so they keep each workflow deterministic and free of runtime-specific
branches; StepActivities implements those activities for the worker.
"""

from collections.abc import Mapping
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

from apps.agent.budget import BudgetStopped, budget_stage

with workflow.unsafe.imports_passed_through():
    from temporalio.exceptions import ApplicationError

    from apps.agent.models import (
        AnswerRequest,
        AnswerResult,
        ArticleCandidates,
        ArticleEvidence,
        FinalAnswerInput,
        FinalAnswerOutput,
        FinalBudgetOutput,
        FinalSynthesisOutput,
        Finding,
        Paragraph,
        SearchStep,
        SynthesisInput,
    )
    from backend.budget import BudgetReport, Reservation, current_reservation
    from backend.config import Settings
    from backend.llm import ModelProviderError
    from backend.observability.tracing import observe
    from backend.services.answer_synthesis.answer_synthesis import (
        AnswerSynthesisService,
    )
    from backend.services.evidence import EvidenceService


async def retrieve(
    activity_name: str, request: AnswerRequest, settings: Settings
) -> list[ArticleEvidence]:
    return await workflow.execute_activity(
        activity_name,
        request,
        result_type=list[ArticleEvidence],
        start_to_close_timeout=timedelta(
            seconds=settings.timeout_retrieval_activity_seconds
        ),
        schedule_to_close_timeout=timedelta(
            seconds=settings.timeout_retrieval_activity_total_seconds
        ),
        retry_policy=RetryPolicy(maximum_attempts=3),
    )


def search_step(query: str, evidences: list[ArticleEvidence]) -> SearchStep:
    return SearchStep(query, [evidence.wikipedia_id for evidence in evidences])


def new_budget(request: AnswerRequest) -> BudgetReport | None:
    return BudgetReport(request.budget_usd) if request.budget_usd is not None else None


def model_retry_policy(
    budget_report: BudgetReport | None, settings: Settings
) -> RetryPolicy:
    # A budgeted call is never retried: a retry could spend past the reservation.
    return RetryPolicy(
        maximum_attempts=1 if budget_report else settings.model_max_attempts
    )


async def synthesize(
    synthesis: SynthesisInput,
    budget_report: BudgetReport | None,
    settings: Settings,
) -> AnswerResult:
    """One budgeted synthesis call; raises BudgetStopped when the budget says no."""
    async with budget_stage(
        budget_report, "synthesis", synthesis, settings=settings
    ) as stage:
        answer = await workflow.execute_activity(
            "synthesize_answer",
            synthesis,
            result_type=AnswerResult,
            start_to_close_timeout=timedelta(
                seconds=settings.timeout_model_activity_seconds
            ),
            schedule_to_close_timeout=timedelta(
                seconds=settings.timeout_model_activity_total_seconds
            ),
            retry_policy=model_retry_policy(budget_report, settings),
        )
        stage.record_cost(answer.usage_cost_usd)
    return answer


async def answer_from_evidence(
    request: AnswerRequest,
    evidences: list[ArticleEvidence],
    settings: Settings,
    search_steps: list[SearchStep],
) -> AnswerResult:
    """Synthesize within the request's budget, then record the final answer.

    search_steps are the searches the runtime made to collect the evidence.
    """
    budget_report = new_budget(request)
    answer = AnswerResult("", "No evidence was retrieved.", abstained=True)
    answer.search_steps = search_steps
    if budget_report is not None and not evidences:
        return await finish(answer, budget_report, request, evidences)
    synthesis = SynthesisInput(
        question=request.question,
        trace_context=request.trace_context,
        session_id=request.session_id,
        evidences=evidences,
    )
    try:
        answer = await synthesize(synthesis, budget_report, settings)
        answer.search_steps = search_steps
        answer.model_calls = 1
    except BudgetStopped:
        pass
    return await finish(answer, budget_report, request, evidences)


class UsageTally:
    """Model calls, token usage, timing and cost summed across a run's model calls."""

    def __init__(self) -> None:
        self.calls = 0
        self.usage: dict[str, int] = {}
        self.timing: dict[str, int] = {}
        self.costs: list[float | None] = []

    def add(
        self,
        usage: dict[str, int],
        usage_cost_usd: float | None,
        timing: dict[str, int] | None = None,
    ) -> None:
        self.calls += 1
        for key, value in usage.items():
            self.usage[key] = self.usage.get(key, 0) + value
        for key, value in (timing or {}).items():
            self.timing[key] = self.timing.get(key, 0) + value
        self.costs.append(usage_cost_usd)

    @property
    def usage_cost_usd(self) -> float | None:
        known = [cost for cost in self.costs if cost is not None]
        return sum(known) if known else None


def partial_answer(
    established: list[tuple[Finding, list[Paragraph]]], missing: str
) -> AnswerResult:
    """A cited answer from the hops a run established, when it could not answer
    the whole question.

    established lists each finding with the paragraphs it cites, in the order the
    run found them; the last one is the furthest hop. missing says why the whole
    question went unanswered. Graders judge it like any other answer.
    """
    last_finding, _ = established[-1]
    chain = "; ".join(
        f"{finding.question} → {finding.answer}" for finding, _ in established
    )
    citations = {
        paragraph.paragraph_ref: paragraph
        for _, paragraphs in established
        for paragraph in paragraphs
    }
    return AnswerResult(
        last_finding.answer,
        f"Partial answer. Established: {chain}. Not answered: {missing}",
        list(citations.values()),
        partial=True,
    )


async def finish(
    answer: AnswerResult,
    budget_report: BudgetReport | None,
    request: AnswerRequest,
    evidences: list[ArticleEvidence],
) -> AnswerResult:
    settings = Settings.from_timeout_snapshot(request.timeout_settings)
    answer.article_candidates = ArticleCandidates(
        list(dict.fromkeys(evidence.wikipedia_id for evidence in evidences)),
        request.limit,
        evidences[0].corpus_version if evidences else "",
    )
    if budget_report is not None and budget_report.stop_reason:
        stopped = "Budget enforcement stopped the run: " + budget_report.stop_reason
        if answer.partial:
            # Built from hops paid for before the stop, so it keeps its answer.
            answer.explanation = f"{answer.explanation} {stopped}"
        else:
            answer.short_answer = ""
            answer.citations = []
            answer.abstained = True
            answer.explanation = stopped
    answer.budget = budget_report
    try:
        await workflow.execute_activity(
            "record_answer_result",
            FinalAnswerInput(answer, request.trace_context, request.session_id),
            result_type=FinalAnswerOutput,
            start_to_close_timeout=timedelta(
                seconds=settings.timeout_record_result_seconds
            ),
            schedule_to_close_timeout=timedelta(
                seconds=settings.timeout_record_result_total_seconds
            ),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
    except ActivityError:
        workflow.logger.warning("Could not record the finalized answer trace span")
    return answer


class StepActivities:
    """Retrieve, synthesize and record: the activities every runtime shares."""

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
        return await self.evidence_services[request.corpus].asearch_evidences(
            request.question, request.limit
        )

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
            partial=answer.partial,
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
