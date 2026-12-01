import json
from types import SimpleNamespace

import pytest

from backend.budget import Reservation
from backend.config import Settings
from backend.domains.kilt import ArticleEvidence
from backend.services.agent_loop.agent_loop import (
    BYTES_PER_TOKEN,
    AgentLoopService,
    AnswerOnlyResponse,
    FuseInput,
    LabelledFinding,
    LoopTurn,
    LoopTurnInput,
    SearchOrAnswerResponse,
    tool_result,
)


class FakeModel:
    provider = "ollama_chat"
    model = "ollama_chat/qwen3.8"

    def __init__(self):
        self.quoted = []

    def quote(self, messages, schema):
        self.quoted.append((messages, schema))
        return Reservation(self.model, 10, 0.01)

    def quote_input_tokens(self, input_tokens):
        return Reservation(self.model, 10, input_tokens / 1e6)


class FakeRanker:
    """Scores a paragraph by how many query words it contains."""

    async def score(self, question, candidates):
        words = set(question.lower().split())
        return [
            float(len(words & set(c.paragraph.text.lower().split())))
            for c in candidates
        ]


def service(**settings):
    return AgentLoopService(
        Settings(**settings), model=FakeModel(), passage_ranker=FakeRanker()
    )


def reply(**fields):
    base = {
        "thought": "t",
        "findings": [],
        "tool": "search",
        "queries": [],
        "short_answer": "",
        "explanation": "",
        "citations": [],
        "complete": True,
        "abstained": False,
    }
    return json.dumps(base | fields)


def test_parse_reads_a_search_with_deduplicated_queries():
    decision = service().parse(
        reply(queries=["Who directed X?", " Who directed X? ", "X director"]),
        "stop",
        None,
    )
    assert decision.problem is None
    assert decision.tool == "search"
    assert decision.queries == ["Who directed X?", "X director"]


@pytest.mark.parametrize(
    ("content", "finish", "problem"),
    [
        (None, "stop", "incomplete response"),
        (reply(), "length", "incomplete response"),
        ("{not json", "stop", "invalid JSON"),
        (reply(queries=[]), "stop", "search needs 1 to 3 queries"),
        (reply(queries=["a", "b", "c", "d"]), "stop", "search needs 1 to 3 queries"),
        (
            reply(tool="answer", short_answer="Ann"),
            "stop",
            "an answer needs short_answer and citations",
        ),
    ],
)
def test_parse_names_why_a_reply_is_unusable(content, finish, problem):
    assert service().parse(content, finish, None).problem == problem


def test_an_answer_only_turn_rejects_a_search():
    content = reply(tool="search", queries=["q"])
    assert service().parse(content, "stop", "max_turns").problem == "invalid JSON"


def test_parse_reads_an_answer_and_its_findings():
    content = reply(
        tool="answer",
        short_answer="Ann",
        citations=["P2", "P2"],
        complete=False,
        findings=[{"question": "Band?", "answer": "B", "citations": ["P1"]}],
    )
    decision = service().parse(content, "stop", None)
    assert decision.problem is None
    assert decision.citations == ["P2"]
    assert not decision.complete
    assert decision.findings == [LabelledFinding("Band?", "B", ["P1"])]


def test_messages_replay_the_transcript_and_say_why_a_turn_may_only_answer():
    turn = LoopTurn(1, '{"tool": "search"}', tool_result='{"turn": 1}')
    data = LoopTurnInput("Q?", [turn], 8, answer_only_reason="budget")
    loop = service()
    messages = loop.messages(data)
    assert [m["role"] for m in messages] == [
        "system",
        "user",
        "assistant",
        "user",
        "user",
    ]
    assert json.loads(messages[1]["content"]) == {"question": "Q?"}
    assert "(budget)" in messages[-1]["content"]
    assert loop.response_schema(data) is AnswerOnlyResponse
    data.answer_only_reason = None
    assert loop.response_schema(data) is SearchOrAnswerResponse


def test_the_worst_answer_is_priced_at_the_token_cap():
    reservation = service(agent_loop_context_max_tokens=1000).quote_worst_answer()
    assert reservation.reserved_cost_usd * 1e6 > 1000 * BYTES_PER_TOKEN


def article(name, *paragraphs):
    return ArticleEvidence(name, "v", name, name, list(paragraphs))


async def test_fusion_lifts_paragraphs_several_queries_rank_high():
    data = FuseInput(
        ["alpha both", "beta"],
        [
            [article("a", "alpha one", "alpha beta both")],
            [article("b", "beta two"), article("a", "alpha one", "alpha beta both")],
        ],
    )
    paragraphs = await service().fuse(data)
    # "alpha beta both" ranks first, then second; "alpha one" second, then third.
    assert [p.text for p in paragraphs] == ["alpha beta both", "alpha one", "beta two"]


async def test_fusion_skips_seen_paragraphs_and_keeps_the_limits():
    data = FuseInput(
        ["word"],
        [[article("a", "word a", "word b", "", "Section::::x", "word c")]],
        seen=["v:a:0"],
    )
    loop = service(agent_loop_result_paragraphs=1)
    assert [p.text for p in await loop.fuse(data)] == ["word b"]
    small = service(agent_loop_result_max_tokens=1)
    assert await small.fuse(data) == []


async def test_check_context_leaves_room_for_a_result_and_a_reply(monkeypatch):
    import litellm

    monkeypatch.setattr(litellm, "token_counter", lambda **kwargs: 6000)
    data = LoopTurnInput("Q?", [], 8)
    tight = service(agent_loop_context_max_tokens=8000)
    assert not (await tight.check_context(data)).fits_another_search
    roomy = service(agent_loop_context_max_tokens=9000)
    check = await roomy.check_context(data)
    assert (check.tokens, check.fits_another_search) == (6000, True)


def test_tool_result_shows_new_paragraphs_notes_and_findings():
    paragraph = SimpleNamespace(title="T", text="x")
    result = json.loads(
        tool_result(
            2,
            8,
            paragraphs={"P3": paragraph},
            findings=[LabelledFinding("Q", "A", ["P1"])],
            notes=["no new paragraphs"],
        )
    )
    assert result == {
        "turn": 2,
        "turns_left": 6,
        "paragraphs": [{"label": "P3", "title": "T", "text": "x"}],
        "notes": ["no new paragraphs"],
        "findings": [{"question": "Q", "answer": "A", "citations": ["P1"]}],
    }
