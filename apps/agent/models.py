import math
from dataclasses import dataclass, field

from backend.budget import BudgetEntry

# Re-export shared payloads to preserve the existing MCP import surface.
from backend.domains.indexes import IndexName
from backend.services.agent_loop.agent_loop import LoopTurnInput
from backend.services.answer_synthesis.answer_synthesis import (
    AnswerResult,
    ArticleCandidates,
    ArticleEvidence,
    Finding,
    Paragraph,
    SearchStep,
    SynthesisInput,
)
from backend.services.planning.planning import PlanInput, ToolPlan

__all__ = [
    "AnswerRequest",
    "AnswerResult",
    "ArticleCandidates",
    "ArticleEvidence",
    "FinalAnswerInput",
    "FinalAnswerOutput",
    "Finding",
    "LoopTurnInput",
    "OracleRequest",
    "PlanInput",
    "Paragraph",
    "SearchStep",
    "SynthesisInput",
    "ToolPlan",
]


@dataclass
class AnswerRequest:
    question: str
    limit: int = 10
    trace_context: dict[str, str] | None = None
    session_id: str | None = None

    budget_usd: float | None = None
    timeout_settings: dict[str, float | int] | None = None
    # Which corpus to search: kilt or musique.
    corpus: IndexName = IndexName.KILT

    def validate(self) -> None:
        if self.budget_usd is not None and (
            not math.isfinite(self.budget_usd) or self.budget_usd <= 0
        ):
            raise ValueError("budget_usd must be finite and positive")
        if not self.question.strip():
            raise ValueError("question must not be empty")
        if not 1 <= self.limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if self.corpus not in tuple(IndexName):
            raise ValueError("corpus must be one of " + ", ".join(IndexName))


@dataclass
class OracleRequest(AnswerRequest):
    """Answer from these (article ID, paragraph ID) pairs instead of searching.

    Gives a ceiling for retrieval improvements.
    """

    gold_paragraphs: list[tuple[str, int]] = field(default_factory=list)

    def validate(self) -> None:
        super().validate()
        if not self.gold_paragraphs:
            raise ValueError("gold_paragraphs must not be empty")


@dataclass
class FinalBudgetOutput:
    limit_usd: float
    entries: list[BudgetEntry]
    stop_reason: str | None
    committed_usd: float
    overrun_usd: float


@dataclass
class FinalSynthesisOutput:
    provider: str = "litellm"
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    usage_cost_usd: float | None = None


@dataclass
class FinalAnswerOutput:
    short_answer: str
    explanation: str
    citations: list[Paragraph] = field(default_factory=list)
    abstained: bool = False
    partial: bool = False
    synthesis: FinalSynthesisOutput = field(default_factory=FinalSynthesisOutput)
    budget: FinalBudgetOutput | None = None
    total_cost_usd: float | None = None


@dataclass
class FinalAnswerInput:
    answer: AnswerResult
    trace_context: dict[str, str] | None = None
    session_id: str | None = None
