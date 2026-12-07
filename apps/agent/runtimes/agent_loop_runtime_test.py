from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from temporalio.converter import DataConverter

from apps.agent.models import AnswerRequest, AnswerResult, ArticleEvidence, Paragraph
from apps.agent.runtimes import agent_loop_runtime as module
from apps.agent.runtimes.agent_loop_runtime import (
    AgentLoopWorkflow,
    LoopState,
    LoopStopReason,
)
from backend.budget import Reservation
from backend.services.agent_loop.agent_loop import (
    ContextCheck,
    LabelledFinding,
    TurnDecision,
)

START = datetime(2026, 11, 30, tzinfo=UTC)


def paragraph(query):
    return Paragraph(f"v:{query}:0", "v", query, 0, query, f"text {query}")


def search(*queries, findings=(), cost=0.01):
    return TurnDecision(
        "{}",
        tool="search",
        queries=list(queries),
        findings=list(findings),
        usage={"prompt_tokens": 10},
        usage_cost_usd=cost,
        model="m",
        timing={"prefill_ms": 100, "decode_ms": 400},
    )


def answer(text, *citations, complete=True, abstained=False, findings=()):
    return TurnDecision(
        "{}",
        tool="answer",
        short_answer=text,
        explanation="because",
        citations=list(citations),
        complete=complete,
        abstained=abstained,
        findings=list(findings),
        usage={"prompt_tokens": 10},
        usage_cost_usd=0.01,
        model="m",
    )


def unusable(problem):
    return TurnDecision("oops", problem=problem, usage_cost_usd=0.01)


class Fake:
    """Fake activities. Turns come from replies, or from a function of the
    turn input; each query finds one article whose paragraph is named after it."""

    def __init__(self, replies, *, fits=True, quote=None, worst=None, fail=None):
        self.replies = replies
        self.fits, self.quote, self.worst = fits, quote, worst
        self.fail = fail or {}
        self.turn_inputs = []
        self.log = []

    async def execute(self, name, data, **kwargs):
        self.log.append(name)
        if name == "loop_turn":
            self.turn_inputs.append(data)
            if "loop_turn" in self.fail:
                raise self.fail["loop_turn"]
            if callable(self.replies):
                return self.replies(data)
            return self.replies.pop(0)
        if name == "quote_loop_turn":
            return self.quote
        if name == "quote_loop_worst_answer":
            return self.worst
        if name == "check_loop_context":
            return ContextCheck(100, self.fits)
        if name == "retrieve_answer_evidence":
            if data.question in self.fail:
                raise self.fail[data.question]
            return [ArticleEvidence(data.question, "v", data.question, "T", ["x"])]
        if name == "fuse_loop_results":
            return [paragraph(q) for q in data.queries if f"v:{q}:0" not in data.seen]
        if name == "record_answer_result":
            return None
        raise AssertionError(name)

    def reasons(self):
        return [data.answer_only_reason for data in self.turn_inputs]


async def run(monkeypatch, fake, clock=None, question="Who leads it?", **request):
    monkeypatch.setattr(module.workflow, "execute_activity", fake.execute)
    monkeypatch.setattr(module.workflow, "now", clock or (lambda: START))
    return await AgentLoopWorkflow().run(AnswerRequest(question, **request))


def activity_error(name):
    from temporalio.exceptions import ActivityError

    return ActivityError(
        "failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type=name,
        activity_id="1",
        retry_state=None,
    )


BAND = LabelledFinding("Which band is Joe in?", "Band", ["P1"])


async def test_a_two_hop_run_searches_twice_then_answers(monkeypatch):
    fake = Fake(
        [
            search("Which band is Joe in?"),
            search("Who leads Band?", findings=[BAND]),
            answer("Ann", "P2", findings=[BAND]),
        ]
    )
    result = await run(monkeypatch, fake)
    assert result.short_answer == "Ann"
    assert result.citations == [paragraph("Who leads Band?")]
    assert result.final_state == LoopState.ANSWERED
    assert not result.partial
    assert result.stop_reason is None
    assert [s.query for s in result.search_steps] == [
        "Which band is Joe in?",
        "Who leads Band?",
    ]
    assert result.model_calls == 3
    assert result.usage == {"prompt_tokens": 30}
    # Each turn keeps its own timing; the run sums the turns that had one.
    assert [t["timing"] for t in result.loop_turns] == [
        {"prefill_ms": 100, "decode_ms": 400},
        {"prefill_ms": 100, "decode_ms": 400},
        {},
    ]
    assert result.model_timing == {"prefill_ms": 200, "decode_ms": 800}
    # The third turn sees both searches' results.
    last = fake.turn_inputs[-1]
    assert [t.shown for t in last.turns] == [["P1"], ["P2"]]
    assert '"label": "P2"' in last.turns[-1].tool_result
    assert fake.reasons() == [None, None, None]
    converter = DataConverter.default
    assert await converter.decode(await converter.encode([result]), [AnswerResult]) == [
        result
    ]


async def test_query_variants_run_in_parallel_and_fuse(monkeypatch):
    fake = Fake([search("a", "b"), answer("X", "P1", "P2")])
    result = await run(monkeypatch, fake)
    assert [s.query for s in result.search_steps] == ["a", "b"]
    assert len(result.citations) == 2
    assert fake.log.count("fuse_loop_results") == 1


async def test_the_last_turn_may_only_answer(monkeypatch):
    def reply(data):
        if data.answer_only_reason is None:
            return search(f"q{len(data.turns)}")
        return answer("X", "P1")

    fake = Fake(reply)
    result = await run(monkeypatch, fake)
    assert fake.reasons() == [None] * 7 + ["max_turns"]
    assert result.stop_reason == "max_turns"
    assert result.final_state == LoopState.ANSWERED
    assert len(result.search_steps) == 7


async def test_a_full_transcript_forces_an_answer(monkeypatch):
    fake = Fake([search("q"), answer("X", "P1")], fits=False)
    result = await run(monkeypatch, fake)
    # The first turn is the question alone, so it is not checked.
    assert fake.reasons() == [None, "context"]
    assert result.stop_reason == "context"


async def test_the_run_deadline_forces_an_answer(monkeypatch):
    times = iter([START, START, START + timedelta(seconds=700)])
    fake = Fake([search("q"), answer("X", "P1")])
    result = await run(monkeypatch, fake, clock=lambda: next(times))
    # 700 s gone plus two 210 s model calls passes the 1,080 s deadline.
    assert fake.reasons() == [None, "deadline"]
    assert result.stop_reason == "deadline"


async def test_budget_headroom_forces_an_answer_before_it_runs_out(monkeypatch):
    def reply(data):
        if data.answer_only_reason is None:
            return search(f"q{len(data.turns)}")
        return answer("X", "P1")

    worst = Reservation("m", 10, 0.04)
    fake = Fake(reply, quote=Reservation("m", 10, 0.04), worst=worst)
    result = await run(monkeypatch, fake, budget_usd=0.1)
    # Each turn settles at 0.01; search stops once less than 0.08 is left.
    assert fake.reasons() == [None, None, None, "budget"]
    assert result.short_answer == "X"
    assert result.budget.stop_reason is None
    assert result.budget.committed_usd == pytest.approx(0.04)


async def test_a_refused_reservation_stops_and_abstains(monkeypatch):
    worst = Reservation("m", 10, 0.04)
    fake = Fake([], quote=Reservation("m", 10, 0.04), worst=worst)
    result = await run(monkeypatch, fake, budget_usd=0.03)
    assert result.final_state == LoopState.STOPPED
    assert result.stop_reason == LoopStopReason.BUDGET
    assert result.abstained
    assert result.explanation == (
        "Budget enforcement stopped the run: insufficient_budget"
    )
    assert fake.turn_inputs == []


async def test_a_failed_budgeted_model_call_stops_the_run(monkeypatch):
    worst = Reservation("m", 10, 0.01)
    fake = Fake(
        [],
        quote=Reservation("m", 10, 0.01),
        worst=worst,
        fail={"loop_turn": activity_error("loop_turn")},
    )
    result = await run(monkeypatch, fake, budget_usd=1.0)
    assert result.stop_reason == LoopStopReason.BUDGET
    assert result.budget.stop_reason == "unknown_provider_outcome"
    assert result.abstained


async def test_a_failed_model_call_without_a_budget_stops_the_run(monkeypatch):
    fake = Fake([], fail={"loop_turn": activity_error("loop_turn")})
    result = await run(monkeypatch, fake)
    assert result.final_state == LoopState.STOPPED
    assert result.stop_reason.startswith("model_failed: ")
    assert result.abstained


async def test_a_failed_search_goes_back_to_the_model(monkeypatch):
    fake = Fake(
        [search("bad", "good"), answer("X", "P1")],
        fail={"bad": activity_error("retrieve_answer_evidence")},
    )
    result = await run(monkeypatch, fake)
    assert result.short_answer == "X"
    assert [s.query for s in result.search_steps] == ["good"]
    assert "search failed for 'bad'" in fake.turn_inputs[1].turns[0].tool_result


@pytest.mark.parametrize(
    ("first", "problem"),
    [
        (unusable("invalid JSON"), "invalid JSON"),
        (answer("X", "P9"), "citations not shown to you: P9"),
    ],
)
async def test_an_unusable_turn_goes_back_to_the_model(monkeypatch, first, problem):
    fake = Fake([first, search("q"), answer("X", "P1")])
    result = await run(monkeypatch, fake)
    assert result.short_answer == "X"
    assert result.loop_turns[0]["problem"] == problem
    assert problem in fake.turn_inputs[1].turns[0].tool_result


async def test_a_repeated_query_is_not_run_again(monkeypatch):
    fake = Fake([search("q"), search("q"), answer("X", "P1")])
    result = await run(monkeypatch, fake)
    assert [s.query for s in result.search_steps] == ["q"]
    assert result.loop_turns[1]["problem"].startswith("every query was already")


async def test_an_unusable_last_turn_stops_with_max_turns(monkeypatch):
    def reply(data):
        if data.answer_only_reason is None:
            return search(f"q{len(data.turns)}", findings=[BAND])
        return unusable("invalid JSON")

    fake = Fake(reply)
    result = await run(monkeypatch, fake)
    assert result.final_state == LoopState.STOPPED
    assert result.stop_reason == LoopStopReason.MAX_TURNS
    # The findings it kept give a cited partial answer.
    assert result.partial
    assert result.short_answer == "Band"


async def test_a_forced_incomplete_answer_is_partial(monkeypatch):
    fake = Fake([search("q"), answer("Band", "P1", complete=False)], fits=False)
    result = await run(monkeypatch, fake)
    assert result.partial
    assert not result.abstained
    assert result.stop_reason == "context"


async def test_an_abstention_with_findings_becomes_a_partial_answer(monkeypatch):
    fake = Fake([search("q"), answer("", abstained=True, findings=[BAND])])
    result = await run(monkeypatch, fake)
    assert result.final_state == LoopState.ABSTAINED
    assert result.partial
    assert result.short_answer == "Band"
    assert result.citations == [paragraph("q")]


async def test_a_finding_citing_an_unseen_paragraph_is_dropped(monkeypatch):
    unseen = LabelledFinding("Who?", "Ann", ["P7"])
    fake = Fake([search("q", findings=[unseen]), answer("X", "P1")])
    result = await run(monkeypatch, fake)
    assert result.loop_turns[0]["findings"] == []
    assert "finding dropped" in fake.turn_inputs[1].turns[0].tool_result


def test_only_listed_transitions_are_allowed():
    loop_workflow = AgentLoopWorkflow()
    loop_workflow.state = LoopState.SEARCHING
    with pytest.raises(ValueError, match="invalid transition"):
        loop_workflow._transition(LoopState.ANSWERED, SimpleNamespace(turns=[]), "t")


async def test_current_state_reports_the_state_and_turn(monkeypatch):
    loop_workflow = AgentLoopWorkflow()
    assert loop_workflow.current_state() == {"state": "deciding", "turn": 0}


async def test_turn_records_leave_out_the_raw_reply_and_paragraph_text(monkeypatch):
    fake = Fake([search("q"), answer("X", "P1")])
    result = await run(monkeypatch, fake)
    assert "tool_result" not in result.loop_turns[0]
    assert "response" not in result.loop_turns[0]
    assert result.loop_turns[0]["shown"] == ["P1"]


async def test_every_activity_input_carries_the_runs_trace_context(monkeypatch):
    context = {"traceparent": "00-abc-def-01"}
    seen = []
    fake = Fake(
        [search("q"), answer("X", "P1")],
        quote=Reservation("m", 10, 0.01),
        worst=Reservation("m", 10, 0.01),
    )
    execute = fake.execute

    async def record(name, data, **kwargs):
        seen.append((name, getattr(data, "trace_context", None)))
        return await execute(name, data, **kwargs)

    fake.execute = record
    await run(monkeypatch, fake, budget_usd=1.0, trace_context=context)
    missing = [name for name, found in seen if found != context]
    assert missing == []
    assert {name for name, _ in seen} >= {
        "quote_loop_worst_answer",
        "check_loop_context",
        "quote_loop_turn",
        "loop_turn",
        "retrieve_answer_evidence",
        "fuse_loop_results",
        "record_answer_result",
    }
