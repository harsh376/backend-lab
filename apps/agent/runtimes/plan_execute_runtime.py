"""Runtime A: plan a graph of tool calls, then run it.

The model plans once and never revises the plan after it starts running. A plan
that cannot run gets one repair turn before the fallback plan is used. Calls
whose inputs are ready run in parallel; an answer call's short answer is piped
into later calls that reference it as {Ek}. A call whose input is missing is
skipped. The plan's last call answers the question, and its result is the
run's answer. If it did not answer but earlier calls did, the run gives a cited
partial answer from those instead of abstaining.
"""

import asyncio
from dataclasses import asdict, dataclass, replace
from datetime import timedelta

from temporalio import activity, workflow

from apps.agent.budget import BudgetStopped, budget_stage
from apps.agent.runtimes.steps import (
    UsageTally,
    finish,
    model_retry_policy,
    new_budget,
    partial_answer,
    retrieve,
    search_step,
    synthesize,
)

with workflow.unsafe.imports_passed_through():
    from temporalio.exceptions import ActivityError, ApplicationError

    from apps.agent.models import (
        AnswerRequest,
        AnswerResult,
        ArticleEvidence,
        Finding,
        SearchStep,
        SynthesisInput,
    )
    from backend.budget import BudgetReport, Reservation, current_reservation
    from backend.config import Settings
    from backend.llm import ModelProviderError
    from backend.observability.tracing import observe
    from backend.services.planning.planning import (
        ANSWER,
        SEARCH,
        PlanInput,
        PlannedCall,
        PlanningService,
        RejectedPlan,
        ToolPlan,
        fill,
    )


@dataclass
class SearchResult:
    step: SearchStep
    articles: list[ArticleEvidence]


@dataclass
class ToolFailed:
    """A tool call whose activity still failed after its retries."""

    error: str


class _Run:
    """Per-run state while the plan executes."""

    def __init__(self, request, budget_report, settings):
        self.request: AnswerRequest = request
        self.budget_report: BudgetReport | None = budget_report
        self.settings: Settings = settings
        self.tally = UsageTally()
        # Results by call id.
        self.steps: dict[str, SearchStep] = {}  # searches
        self.searched: dict[str, list[ArticleEvidence]] = {}  # searches
        self.answers: dict[str, AnswerResult] = {}  # answer calls, incl. abstained
        self.findings: dict[str, Finding] = {}  # answer calls that answered
        self.failed: list[str] = []  # e.g. "E3 search"
        # The plan's last call answers the original question as written.
        self.final_id: str | None = None

    def short_answers(self) -> dict[str, str]:
        return {i: f.answer for i, f in self.findings.items()}


@workflow.defn
class PlanExecuteWorkflow:
    @workflow.run
    async def run(self, request: AnswerRequest) -> AnswerResult:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        request.validate()
        state = _Run(request, new_budget(request), settings)
        answer = AnswerResult(
            "", "The plan's final answer call did not run.", abstained=True
        )
        stop_reason = None
        planned = None
        repairs: list[str] = []
        rejected: list[RejectedPlan] = []
        try:
            plan = await self._plan(state)
            if plan.problem is not None:
                # One repair turn: the planner sees its plan and why it was
                # rejected. If that plan is unusable too, run the fallback.
                rejected.append(RejectedPlan(plan.problem, plan.response))
                plan = await self._plan(state, rejected[-1])
            if plan.problem is not None:
                rejected.append(RejectedPlan(plan.problem, plan.response))
                stop_reason = f"plan_fallback: {plan.problem}"
            repairs = plan.repairs
            planned = [asdict(call) for call in plan.calls]
            state.final_id = plan.calls[-1].id
            await self._execute(plan.calls, state)
            # A valid plan ends with the answer call for the whole question.
            answer = state.answers.get(plan.calls[-1].id, answer)
        except BudgetStopped:
            pass
        if answer.abstained and state.findings:
            # The chain broke after some hops were answered: give those, cited,
            # instead of abstaining.
            answer = partial_answer(
                [
                    (finding, state.answers[call_id].citations)
                    for call_id, finding in state.findings.items()
                ],
                answer.explanation,
            )
        answer.search_steps = list(state.steps.values())
        answer.model_calls = state.tally.calls
        answer.usage = state.tally.usage
        answer.usage_cost_usd = state.tally.usage_cost_usd
        if state.failed:
            failed = "tool_failed: " + ", ".join(state.failed)
            stop_reason = f"{stop_reason}; {failed}" if stop_reason else failed
        answer.stop_reason = stop_reason
        answer.plan = planned
        answer.plan_repairs = repairs
        answer.rejected_plans = [asdict(r) for r in rejected]
        searched = [e for found in state.searched.values() for e in found]
        return await finish(answer, state.budget_report, request, searched)

    async def _execute(self, calls: list[PlannedCall], state: _Run) -> None:
        """Run the plan in waves.

        Each wave runs, in parallel, every remaining call whose inputs have all
        finished. Calls only read state; their results are recorded after the
        wave, in plan order. A call whose inputs are missing skips itself (see
        _call_tool) and still counts as finished, so later calls are not left
        waiting.
        """
        remaining = list(calls)
        finished: set[str] = set()  # ids of calls that ran or were skipped
        while remaining:
            # A valid plan only refers backwards, so every wave has a call.
            wave = [c for c in remaining if set(c.depends_on) <= finished]
            remaining = [c for c in remaining if c not in wave]
            outcomes = await asyncio.gather(
                *(self._call_tool(c, state) for c in wave), return_exceptions=True
            )
            finished.update(c.id for c in wave)
            budget_stop = None
            for call, outcome in zip(wave, outcomes, strict=True):
                if isinstance(outcome, BudgetStopped):
                    budget_stop = outcome
                elif isinstance(outcome, BaseException):
                    raise outcome  # a bug or cancellation, not a tool failure
                else:
                    self._record(call, outcome, state)
            # Stop only after the rest of the wave is saved.
            if budget_stop is not None:
                raise budget_stop

    async def _call_tool(
        self, call: PlannedCall, state: _Run
    ) -> SearchResult | AnswerResult | ToolFailed | None:
        """Run one call without changing state; None when it is skipped.

        A search returns its step and articles; an answer returns the
        synthesis result, which may have abstained. A tool whose activity
        fails after its retries returns ToolFailed, and the calls that use it
        are skipped. A budget stop raises BudgetStopped.
        """
        # None when an {Ek} answer it uses abstained or was skipped.
        text = self._text(call, state)
        if call.tool == SEARCH:
            if text is None:
                return None
            try:
                found = await retrieve(
                    "retrieve_answer_evidence",
                    replace(state.request, question=text),
                    state.settings,
                )
            except ActivityError as error:
                return ToolFailed(str(error.cause or error))
            return SearchResult(search_step(text, found), found)
        elif call.tool == ANSWER:
            # Paragraphs from the searches it depends on, plus those cited by
            # the answers it depends on, which also show as findings.
            paragraphs = [
                paragraph
                for dependency in call.depends_on
                for article in state.searched.get(dependency, [])
                for paragraph in article.citation_paragraphs()
            ] + [
                paragraph
                for dependency in call.depends_on
                if dependency in state.findings
                for paragraph in state.answers[dependency].citations
            ]
            if text is None or not paragraphs:
                return None
            try:
                return await synthesize(
                    SynthesisInput(
                        question=text,
                        trace_context=state.request.trace_context,
                        session_id=state.request.session_id,
                        paragraphs=list(
                            {p.paragraph_ref: p for p in paragraphs}.values()
                        ),
                        findings=[
                            state.findings[d]
                            for d in call.depends_on
                            if d in state.findings
                        ],
                    ),
                    state.budget_report,
                    state.settings,
                )
            except ActivityError as error:
                # Only without a budget: with one, the budget stage turns a
                # failed model call into BudgetStopped.
                return ToolFailed(str(error.cause or error))
        else:
            raise ValueError(f"unknown tool: {call.tool}")

    @staticmethod
    def _record(
        call: PlannedCall,
        outcome: SearchResult | AnswerResult | ToolFailed | None,
        state: _Run,
    ) -> None:
        """Save one call's result to state."""
        if outcome is None:  # skipped: an input was missing
            pass
        elif isinstance(outcome, ToolFailed):
            state.failed.append(f"{call.id} {call.tool}")
        elif isinstance(outcome, SearchResult):
            state.steps[call.id] = outcome.step
            state.searched[call.id] = outcome.articles
        elif isinstance(outcome, AnswerResult):
            state.tally.add(outcome.usage, outcome.usage_cost_usd)
            state.answers[call.id] = outcome
            if not outcome.abstained:
                # Filled with earlier answers only, as the call itself was.
                question = PlanExecuteWorkflow._text(call, state)
                state.findings[call.id] = Finding(question, outcome.short_answer)
                for dependency in call.depends_on:
                    step = state.steps.get(dependency)
                    if step is not None and step.answer is None:
                        step.answer = outcome.short_answer
        else:
            raise TypeError(f"unexpected result for {call.id}: {outcome!r}")

    @staticmethod
    def _text(call: PlannedCall, state: _Run) -> str | None:
        """The call's question or query, with earlier answers filled in.

        The last call asks the original question, so the planner cannot drop
        or invent qualifiers in the final answer; its answer dependencies
        still reach it as findings.
        """
        if call.id == state.final_id:
            return state.request.question
        return fill(call.text, state.short_answers())

    @staticmethod
    async def _plan(state: _Run, rejected: RejectedPlan | None = None) -> ToolPlan:
        data = PlanInput(
            state.request.question,
            state.request.trace_context,
            state.request.session_id,
            rejected=rejected,
        )
        async with budget_stage(
            state.budget_report, "plan", data, settings=state.settings
        ) as stage:
            plan = await workflow.execute_activity(
                "plan_tool_calls",
                data,
                result_type=ToolPlan,
                start_to_close_timeout=timedelta(
                    seconds=state.settings.timeout_model_activity_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=state.settings.timeout_model_activity_total_seconds
                ),
                retry_policy=model_retry_policy(state.budget_report, state.settings),
            )
            stage.record_cost(plan.usage_cost_usd)
        state.tally.add(plan.usage, plan.usage_cost_usd)
        return plan


class PlanExecuteActivities:
    def __init__(self, planning_service: PlanningService):
        self.planning_service = planning_service

    @activity.defn(name="quote_plan")
    @observe()
    async def aquote_plan(self, data: PlanInput) -> Reservation:
        return self.planning_service.quote(data)

    @activity.defn(name="plan_tool_calls")
    @observe()
    async def aplan(self, data: PlanInput) -> ToolPlan:
        token = current_reservation.set(data.reservation)
        try:
            return await self.planning_service.plan(data)
        except ModelProviderError as error:
            raise ApplicationError(
                str(error), type=error.error_type, non_retryable=True
            ) from None
        finally:
            current_reservation.reset(token)
