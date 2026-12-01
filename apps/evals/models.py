"""Evaluation dataset schemas and execution response contracts."""

from datetime import date
from enum import StrEnum
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.domains.indexes import IndexName

type RetrievalSummary = dict[str, float | int | None]


class AnswerSummary(TypedDict):
    correctness: float | None
    correctness_count: int
    right: NotRequired[int]
    wrong: NotRequired[int]
    abstained: NotRequired[int]
    # Of right + wrong, the cited partial answers, and how many were right.
    partial: NotRequired[int]
    partial_right: NotRequired[int]
    right_when_answered: NotRequired[float | None]
    search: NotRequired[dict[str, float | int | dict[str, int] | None]]


class EvalRunResponse(TypedDict):
    run_id: str
    status: str
    experiment_id: NotRequired[str]
    experiment_url: NotRequired[str]
    coverage: NotRequired[dict[str, int]]
    results: NotRequired[list[dict]]
    summary: NotRequired[AnswerSummary]
    retrieval_summary: NotRequired[RetrievalSummary]


class EvalType(StrEnum):
    ANSWER = "answer"
    RETRIEVAL = "retrieval"


class Runtime(StrEnum):
    """How an answer eval gets its evidence."""

    PIPELINE = "pipeline"
    # Answer from each case's first gold evidence set, skipping search.
    ORACLE = "oracle"
    # Plan a graph of search and answer calls, run it, then synthesize.
    PLAN_EXECUTE = "plan_execute"
    # One search or answer per turn, deciding after each result.
    AGENT_LOOP = "agent_loop"


class LocalDataset(StrEnum):
    """Bundled datasets, each a directory holding dev.json and manifest.json."""

    KILT_V1 = "kilt-v1"
    MUSIQUE_V1 = "musique-v1"
    # Prompt tuning only; never reported as results.
    MUSIQUE_V1_TRAIN = "musique-v1-train"
    # 60 dev cases disjoint from musique-v1, kept unseen for final results.
    MUSIQUE_V1_HELDOUT = "musique-v1-heldout"


class VerificationTag(StrEnum):
    """Capabilities established by structural checks against the local corpus."""

    PAGE_VERIFIED = "page_verified"
    PASSAGE_VERIFIED = "passage_verified"


class EvalSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["local", "langfuse"] = "local"
    dataset_id: str | None = Field(default=None, min_length=1)
    version: str | None = Field(default=None, min_length=1)
    dataset: str = Field(min_length=1)
    split: Literal["train", "dev", "test"]
    record_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    original_output: Any


class Evidence(BaseModel):
    model_config = ConfigDict(extra="allow")

    wikipedia_id: str = Field(min_length=1)
    start_paragraph_id: int = Field(ge=0)
    end_paragraph_id: int = Field(ge=0)

    @model_validator(mode="after")
    def ordered_span(self):
        if self.end_paragraph_id < self.start_paragraph_id:
            raise ValueError("end_paragraph_id precedes start_paragraph_id")
        return self


class CaseReview(BaseModel):
    """Review of a case's gold answers and evidence against the corpus snapshot."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["keep", "amend", "reject"]
    reason: str = Field(min_length=1)
    reviewed: date


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    group_id: str = Field(min_length=1)
    question: str = Field(min_length=1, pattern=r"\S")
    source: EvalSource
    accepted_answers: list[str]
    answerable: bool
    corpus: IndexName = Field(
        default=IndexName.KILT,
        description=(
            "Corpus the evidence IDs refer to. It travels with the case, so hosted "
            "copies are answered from the same index."
        ),
    )
    evidence_sets: list[list[Evidence]]
    tags: list[str] = Field(
        default_factory=list,
        description=(
            "Task labels and independent verification capabilities. page_verified: "
            "all declared evidence pages resolve uniquely. passage_verified: all "
            "declared paragraph ranges and supplied character offsets are valid. "
            "Neither tag establishes semantic support. Missing tags mean capability "
            "has not been established. rejected excludes a case from evaluation."
        ),
    )
    review: CaseReview | None = Field(
        default=None,
        description=(
            "Review decision for this case. Amended cases keep their original gold "
            "in source.original_output; rejected cases carry the rejected tag."
        ),
    )

    @model_validator(mode="after")
    def check_gold(self):
        if self.answerable and not any(a.strip() for a in self.accepted_answers):
            raise ValueError("answerable cases require an accepted answer")
        if any(not evidence_set for evidence_set in self.evidence_sets):
            raise ValueError("evidence sets must not be empty")
        if self.review is not None and (self.review.decision == "reject") != (
            "rejected" in self.tags
        ):
            raise ValueError("a reject review and the rejected tag must agree")
        return self
