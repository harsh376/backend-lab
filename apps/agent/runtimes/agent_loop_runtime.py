"""Runtime B: an agent loop that makes one tool call per turn.

Each turn is one model call that either searches (1 to 3 query variants, run in
parallel and fused with RRF) or answers. The model sees every earlier result, so
it can rephrase a search that failed or look for the next hop. A turn's tools
are limited to answer when the turn cap, the run deadline, the transcript token
cap or the budget would not allow another search. The run is a state machine:
DECIDING and SEARCHING alternate until it ends ANSWERED, ABSTAINED or STOPPED.
"""

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

from apps.agent.budget import BudgetStopped, budget_stage
from apps.agent.runtimes.steps import (
    UsageTally,
    finish,
    model_retry_policy,
    new_budget,
    partial_answer,
    retrieve,
    search_step,
)

with workflow.unsafe.imports_passed_through():
    from temporalio.exceptions import ActivityError, ApplicationError

    from apps.agent.models import (
        AnswerRequest,
        AnswerResult,
        ArticleEvidence,
        Finding,
        Paragraph,
        SearchStep,
    )
    from backend.budget import BudgetReport, Reservation, current_reservation
    from backend.config import Settings
    from backend.llm import ModelProviderError
    from backend.observability.tracing import observe
    from backend.services.agent_loop.agent_loop import (
        ANSWER,
        SEARCH,
        AgentLoopService,
        AnswerOnlyReason,
        ContextCheck,
        FuseInput,
        LabelledFinding,
        LoopTurn,
        LoopTurnInput,
        TurnDecision,
        tool_result,
    )


class LoopState(StrEnum):
    DECIDING = "deciding"
    SEARCHING = "searching"
    ANSWERED = "answered"
    ABSTAINED = "abstained"
    STOPPED = "stopped"


class LoopStopReason(StrEnum):
    # The last turn's reply could not be used.
    MAX_TURNS = "max_turns"
    # The answer turn forced by the run deadline could not be used.
    DEADLINE = "deadline"
    # budget_stage refused or lost a model call.
    BUDGET = "budget"
    # The model activity failed after its retries (unbudgeted runs).
    MODEL_FAILED = "model_failed"


TRANSITIONS: dict[LoopState, set[LoopState]] = {
    LoopState.DECIDING: {
        LoopState.SEARCHING,
        LoopState.ANSWERED,
        LoopState.ABSTAINED,
        LoopState.DECIDING,
        LoopState.STOPPED,
    },
    LoopState.SEARCHING: {LoopState.DECIDING},
    LoopState.ANSWERED: set(),
    LoopState.ABSTAINED: set(),
    LoopState.STOPPED: set(),
}
TERMINAL_STATES = {state for state, nexts in TRANSITIONS.items() if not nexts}


@dataclass
class _Loop:
    """Per-run state."""

    request: AnswerRequest
    settings: Settings
    budget_report: BudgetReport | None
    started_at: datetime
    tally: UsageTally = field(default_factory=UsageTally)
    turns: list[LoopTurn] = field(default_factory=list)
    # Paragraphs shown to the model, by label (P1, P2, ...).
    shown: dict[str, Paragraph] = field(default_factory=dict)
    # The latest findings whose citations were all shown.
    findings: list[LabelledFinding] = field(default_factory=list)
    searched: set[str] = field(default_factory=set)
    search_steps: list[SearchStep] = field(default_factory=list)
    evidences: list[ArticleEvidence] = field(default_factory=list)
    # Queries the current SEARCHING state runs, and notes from the turn that
    # chose them.
    pending_queries: list[str] = field(default_factory=list)
    pending_notes: list[str] = field(default_factory=list)
    # The worst-case answer turn, priced once for budgeted runs.
    answer_reserve: Reservation | None = None
    answer: AnswerResult | None = None
    stop_reason: str | None = None
    # The model that served the turns.
    model: str | None = None


@workflow.defn
class AgentLoopWorkflow:
    def __init__(self) -> None:
        self.state = LoopState.DECIDING
        self.turn = 0

    @workflow.query
    def current_state(self) -> dict[str, str | int]:
        return {"state": self.state.value, "turn": self.turn}

    @workflow.run
    async def run(self, request: AnswerRequest) -> AnswerResult:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        request.validate()
        loop = _Loop(request, settings, new_budget(request), workflow.now())
        if loop.budget_report is not None:
            loop.answer_reserve = await self._quote_worst_answer(loop)
        # The state is read through _current_state() because the steps change
        # it; a type checker would otherwise treat it as still DECIDING.
        while self._current_state() not in TERMINAL_STATES:
            if self._current_state() == LoopState.DECIDING:
                await self._decide(loop)
            elif self._current_state() == LoopState.SEARCHING:
                await self._search(loop)
            else:
                raise ValueError(f"no step for state {self.state}")
        return await self._result(loop)

    def _current_state(self) -> LoopState:
        return self.state

    def _transition(self, new_state: LoopState, loop: _Loop, reason: str) -> None:
        """Move to new_state if TRANSITIONS allows it, recording it on the turn."""
        if new_state not in TRANSITIONS[self.state]:
            raise ValueError(f"invalid transition {self.state} -> {new_state}")
        if loop.turns:
            loop.turns[-1].transitions.append(f"{self.state} -> {new_state}: {reason}")
        self.state = new_state

    async def _decide(self, loop: _Loop) -> None:
        """One model call; its tool picks the next state."""
        self.turn += 1
        reason = await self._answer_only_reason(loop)
        data = LoopTurnInput(
            question=loop.request.question,
            turns=list(loop.turns),
            max_turns=loop.settings.agent_loop_max_turns,
            answer_only_reason=reason,
            trace_context=loop.request.trace_context,
            session_id=loop.request.session_id,
        )
        try:
            decision = await self._call_model(data, loop)
        except BudgetStopped:
            loop.stop_reason = LoopStopReason.BUDGET
            self._transition(LoopState.STOPPED, loop, "budget stopped the model call")
            return
        except ActivityError as error:
            # Only without a budget: with one, budget_stage raises BudgetStopped.
            loop.stop_reason = f"{LoopStopReason.MODEL_FAILED}: {error.cause or error}"
            self._transition(LoopState.STOPPED, loop, "model call failed")
            return
        loop.tally.add(decision.usage, decision.usage_cost_usd, decision.timing)
        loop.model = decision.model
        turn = LoopTurn(
            self.turn,
            decision.response,
            answer_only_reason=reason,
            thought=decision.thought,
            tool=decision.tool,
            queries=decision.queries,
            short_answer=decision.short_answer,
            problem=decision.problem,
            timing=decision.timing,
        )
        loop.turns.append(turn)
        notes = self._accept_findings(decision, turn, loop)
        problem = decision.problem or self._problem(decision, loop)
        if problem is not None:
            turn.problem = problem
            turn.tool_result = self._result_json(loop, notes=[problem, *notes])
            if reason == AnswerOnlyReason.MAX_TURNS:
                loop.stop_reason = LoopStopReason.MAX_TURNS
                self._transition(LoopState.STOPPED, loop, problem)
            elif reason == AnswerOnlyReason.DEADLINE:
                # No time is left for another turn.
                loop.stop_reason = LoopStopReason.DEADLINE
                self._transition(LoopState.STOPPED, loop, problem)
            else:
                self._transition(LoopState.DECIDING, loop, problem)
        elif decision.tool == SEARCH:
            loop.pending_queries = [
                q for q in decision.queries if q not in loop.searched
            ]
            # The search's result carries these notes to the model.
            loop.pending_notes = notes
            self._transition(LoopState.SEARCHING, loop, "search")
        elif decision.tool == ANSWER and decision.abstained:
            loop.answer = AnswerResult("", decision.explanation, abstained=True)
            loop.stop_reason = reason
            self._transition(LoopState.ABSTAINED, loop, "abstained")
        elif decision.tool == ANSWER:
            loop.answer = AnswerResult(
                decision.short_answer,
                decision.explanation,
                [loop.shown[label] for label in decision.citations],
                partial=not decision.complete,
            )
            loop.stop_reason = reason
            self._transition(LoopState.ANSWERED, loop, "answered")
        else:
            raise ValueError(f"unknown tool: {decision.tool}")

    @staticmethod
    def _problem(decision: TurnDecision, loop: _Loop) -> str | None:
        """Why a parsed reply still cannot be used, from what the run has seen."""
        if decision.tool == SEARCH:
            if all(query in loop.searched for query in decision.queries):
                return "every query was already searched; try a different query"
            return None
        if decision.tool == ANSWER and not decision.abstained:
            unseen = [c for c in decision.citations if c not in loop.shown]
            if unseen:
                return "citations not shown to you: " + ", ".join(unseen)
        return None

    @staticmethod
    def _accept_findings(
        decision: TurnDecision, turn: LoopTurn, loop: _Loop
    ) -> list[str]:
        """Keep the findings that cite only shown paragraphs; note the rest."""
        if decision.problem is not None:
            return []
        accepted, notes = [], []
        for finding in decision.findings:
            unseen = [c for c in finding.citations if c not in loop.shown]
            if unseen or not finding.citations:
                notes.append(
                    f"finding dropped, it cites no shown paragraph: {finding.question}"
                )
            else:
                accepted.append(finding)
        loop.findings = accepted
        turn.findings = accepted
        return notes

    async def _search(self, loop: _Loop) -> None:
        """Run the turn's queries in parallel, then fuse their results."""
        turn = loop.turns[-1]
        queries, notes = loop.pending_queries, loop.pending_notes
        loop.pending_queries, loop.pending_notes = [], []
        loop.searched.update(queries)
        outcomes = await asyncio.gather(
            *(
                retrieve(
                    "retrieve_answer_evidence",
                    AnswerRequest(
                        query,
                        limit=loop.request.limit,
                        trace_context=loop.request.trace_context,
                        session_id=loop.request.session_id,
                        corpus=loop.request.corpus,
                    ),
                    loop.settings,
                )
                for query in queries
            ),
            return_exceptions=True,
        )
        found_queries, found = [], []
        for query, outcome in zip(queries, outcomes, strict=True):
            if isinstance(outcome, ActivityError):
                notes.append(f"search failed for {query!r}: {outcome.cause or outcome}")
            elif isinstance(outcome, BaseException):
                raise outcome  # a bug or cancellation, not a tool failure
            else:
                found_queries.append(query)
                found.append(outcome)
                loop.search_steps.append(search_step(query, outcome))
                loop.evidences.extend(outcome)
        new: dict[str, Paragraph] = {}
        if found:
            paragraphs = await workflow.execute_activity(
                "fuse_loop_results",
                FuseInput(
                    found_queries,
                    found,
                    [p.paragraph_ref for p in loop.shown.values()],
                    trace_context=loop.request.trace_context,
                    session_id=loop.request.session_id,
                ),
                result_type=list[Paragraph],
                start_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_retrieval_activity_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_retrieval_activity_total_seconds
                ),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            for paragraph in paragraphs:
                label = f"P{len(loop.shown) + 1}"
                loop.shown[label] = paragraph
                new[label] = paragraph
        if found and not new:
            notes.append("no new paragraphs; try a different query")
        turn.shown = list(new)
        turn.tool_result = self._result_json(loop, paragraphs=new, notes=notes)
        self._transition(LoopState.DECIDING, loop, f"{len(new)} new paragraphs")

    def _result_json(
        self,
        loop: _Loop,
        *,
        paragraphs: dict[str, Paragraph] | None = None,
        notes: list[str] | None = None,
    ) -> str:
        return tool_result(
            self.turn,
            loop.settings.agent_loop_max_turns,
            paragraphs=paragraphs,
            findings=loop.findings,
            notes=notes,
        )

    async def _answer_only_reason(self, loop: _Loop) -> AnswerOnlyReason | None:
        """Why this turn may only answer, checked in a fixed order; None if not."""
        if self.turn >= loop.settings.agent_loop_max_turns:
            return AnswerOnlyReason.MAX_TURNS
        elapsed = (workflow.now() - loop.started_at).total_seconds()
        # This turn and an answer turn after it must both fit.
        needed = 2 * loop.settings.timeout_model_activity_seconds
        if elapsed + needed > loop.settings.timeout_agent_loop_run_seconds:
            return AnswerOnlyReason.DEADLINE
        if loop.turns:
            check = await workflow.execute_activity(
                "check_loop_context",
                LoopTurnInput(
                    loop.request.question,
                    list(loop.turns),
                    loop.settings.agent_loop_max_turns,
                    trace_context=loop.request.trace_context,
                    session_id=loop.request.session_id,
                ),
                result_type=ContextCheck,
                start_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_retrieval_activity_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_retrieval_activity_total_seconds
                ),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            if not check.fits_another_search:
                return AnswerOnlyReason.CONTEXT
        if loop.budget_report is not None and loop.answer_reserve is not None:
            # This turn and a worst-case answer turn after it must both fit.
            needed_usd = 2 * loop.answer_reserve.reserved_cost_usd
            if loop.budget_report.remaining_usd < needed_usd:
                return AnswerOnlyReason.BUDGET
        return None

    @staticmethod
    async def _call_model(data: LoopTurnInput, loop: _Loop) -> TurnDecision:
        async with budget_stage(
            loop.budget_report, "loop_turn", data, settings=loop.settings
        ) as stage:
            decision = await workflow.execute_activity(
                "loop_turn",
                data,
                result_type=TurnDecision,
                start_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_model_activity_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_model_activity_total_seconds
                ),
                retry_policy=model_retry_policy(loop.budget_report, loop.settings),
            )
            stage.record_cost(decision.usage_cost_usd)
        return decision

    @staticmethod
    async def _quote_worst_answer(loop: _Loop) -> Reservation | None:
        """Price the dearest answer turn; None if it cannot be priced.

        Without that price the headroom check is skipped, and budget_stage
        still refuses any call the budget cannot cover.
        """
        try:
            return await workflow.execute_activity(
                "quote_loop_worst_answer",
                LoopTurnInput(
                    loop.request.question,
                    [],
                    1,
                    trace_context=loop.request.trace_context,
                    session_id=loop.request.session_id,
                ),
                result_type=Reservation,
                start_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_budget_quote_seconds
                ),
                schedule_to_close_timeout=timedelta(
                    seconds=loop.settings.timeout_budget_quote_total_seconds
                ),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError:
            return None

    @staticmethod
    def _turn_record(turn: LoopTurn) -> dict:
        """A turn for the result, without the raw reply and the paragraph text.

        Those two carry most of a transcript's size: kept, 60 eval answers
        passed Temporal's 2 MB payload limit. The parsed fields and the shown
        labels stay, and search_steps records what each query retrieved.
        """
        record = asdict(turn)
        del record["response"]
        del record["tool_result"]
        return record

    async def _result(self, loop: _Loop) -> AnswerResult:
        answer = loop.answer
        if answer is None:
            answer = AnswerResult(
                "", "The run stopped before an answer turn.", abstained=True
            )
        if answer.abstained and loop.findings:
            # Give the hops established so far, cited, instead of abstaining.
            answer = partial_answer(
                [
                    (
                        Finding(f.question, f.answer),
                        [loop.shown[label] for label in f.citations],
                    )
                    for f in loop.findings
                ],
                answer.explanation,
            )
        answer.final_state = self.state.value
        answer.stop_reason = loop.stop_reason
        answer.search_steps = loop.search_steps
        answer.model_calls = loop.tally.calls
        answer.usage = loop.tally.usage
        answer.usage_cost_usd = loop.tally.usage_cost_usd
        answer.model_timing = loop.tally.timing
        answer.loop_turns = [self._turn_record(turn) for turn in loop.turns]
        answer.model = loop.model
        return await finish(answer, loop.budget_report, loop.request, loop.evidences)


class AgentLoopActivities:
    def __init__(self, service: AgentLoopService):
        self.service = service

    @activity.defn(name="quote_loop_turn")
    @observe()
    async def aquote_turn(self, data: LoopTurnInput) -> Reservation:
        return self.service.quote(data)

    @activity.defn(name="quote_loop_worst_answer")
    @observe()
    async def aquote_worst_answer(self, data: LoopTurnInput) -> Reservation:
        return self.service.quote_worst_answer()

    @activity.defn(name="check_loop_context")
    @observe()
    async def acheck_context(self, data: LoopTurnInput) -> ContextCheck:
        return await self.service.check_context(data)

    @activity.defn(name="loop_turn")
    @observe()
    async def aturn(self, data: LoopTurnInput) -> TurnDecision:
        token = current_reservation.set(data.reservation)
        try:
            return await self.service.turn(data)
        except ModelProviderError as error:
            raise ApplicationError(
                str(error), type=error.error_type, non_retryable=True
            ) from None
        finally:
            current_reservation.reset(token)

    @activity.defn(name="fuse_loop_results")
    @observe(as_type="retriever")
    async def afuse(self, data: FuseInput) -> list[Paragraph]:
        return await self.service.fuse(data)
