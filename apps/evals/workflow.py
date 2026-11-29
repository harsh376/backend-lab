"""Durable eval orchestration; answer execution and scoring run in activities."""

from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from apps.evals.datasets.dataset import DEFAULT_LOCAL_DATASET
    from apps.evals.models import (
        EvalCase,
        EvalType,
        LocalDataset,
        Strategy,
        VerificationTag,
    )
    from backend.config import Settings

TASK_QUEUE = "kilt-evals"


@dataclass
class EvalRunRequest:
    case_id: str | None = None
    limit: int | None = 3
    tags: list[str] = field(default_factory=lambda: [VerificationTag.PAGE_VERIFIED])
    exclude_tags: list[str] = field(default_factory=list)
    timeout: float | None = None
    trace_context: dict[str, str] | None = None
    experiment_name: str | None = None
    hosted_dataset: str | None = None
    eval_type: EvalType = EvalType.ANSWER
    retrieval_limit: int = 100
    timeout_settings: dict[str, float | int] | None = None
    # Bundled local dataset; ignored when hosted_dataset is set.
    dataset: LocalDataset = DEFAULT_LOCAL_DATASET
    # oracle answers from each case's first gold evidence set, skipping search.
    strategy: Strategy = Strategy.PIPELINE

    def __post_init__(self) -> None:
        settings = Settings.from_timeout_snapshot(self.timeout_settings)
        if self.timeout is None:
            self.timeout = (
                settings.timeout_answer_eval_seconds
                if self.eval_type == EvalType.ANSWER
                else settings.timeout_retrieval_eval_seconds
            )

    def validate(self) -> None:
        settings = Settings.from_timeout_snapshot(self.timeout_settings)
        if self.eval_type not in tuple(EvalType):
            raise ValueError("eval_type must be one of " + ", ".join(EvalType))
        if not 1 <= self.retrieval_limit <= 100:
            raise ValueError("retrieval_limit must be between 1 and 100")
        if not 0 < self.timeout <= settings.timeout_eval_max_seconds:
            raise ValueError(
                "timeout must be between 0 and "
                f"{settings.timeout_eval_max_seconds} seconds"
            )
        if self.experiment_name is not None and not self.experiment_name.strip():
            raise ValueError("experiment_name must not be blank")
        if self.hosted_dataset is not None and not self.hosted_dataset.strip():
            raise ValueError("hosted_dataset must not be blank")
        if self.limit is not None and self.limit <= 0:
            raise ValueError("limit must be positive")
        if self.strategy not in tuple(Strategy):
            raise ValueError("strategy must be one of " + ", ".join(Strategy))
        if self.strategy == Strategy.ORACLE and self.eval_type != EvalType.ANSWER:
            raise ValueError("the oracle strategy applies to answer evals only")
        if self.hosted_dataset is None and self.dataset not in tuple(LocalDataset):
            raise ValueError("dataset must be one of " + ", ".join(LocalDataset))


@dataclass
class EvalCaseRequest:
    case: EvalCase
    timeout: float | None = None
    trace_context: dict[str, str] | None = None
    experiment_name: str | None = None
    eval_type: EvalType = EvalType.ANSWER
    retrieval_limit: int = 100
    timeout_settings: dict[str, float | int] | None = None
    dataset: LocalDataset = DEFAULT_LOCAL_DATASET
    # oracle answers from each case's first gold evidence set, skipping search.
    strategy: Strategy = Strategy.PIPELINE

    def __post_init__(self) -> None:
        settings = Settings.from_timeout_snapshot(self.timeout_settings)
        if self.timeout is None:
            self.timeout = (
                settings.timeout_answer_eval_seconds
                if self.eval_type == EvalType.ANSWER
                else settings.timeout_retrieval_eval_seconds
            )


@workflow.defn
class EvalWorkflow:
    @workflow.run
    async def run(self, request: EvalRunRequest) -> list[dict]:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        try:
            request.validate()
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error
        cases = await workflow.execute_activity(
            "load_eval_cases",
            request,
            result_type=list[EvalCase],
            start_to_close_timeout=timedelta(
                seconds=(
                    settings.timeout_hosted_dataset_load_seconds
                    if request.hosted_dataset is not None
                    else settings.timeout_local_dataset_load_seconds
                )
            ),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        results = []
        for case in cases:
            try:
                result = await workflow.execute_activity(
                    "evaluate_retrieval_case"
                    if request.eval_type == EvalType.RETRIEVAL
                    else "evaluate_mcp_case",
                    EvalCaseRequest(
                        case=case,
                        timeout=request.timeout,
                        trace_context=request.trace_context,
                        experiment_name=request.experiment_name,
                        eval_type=request.eval_type,
                        retrieval_limit=request.retrieval_limit,
                        timeout_settings=settings.timeout_snapshot(),
                        dataset=request.dataset,
                        strategy=request.strategy,
                    ),
                    result_type=dict,
                    start_to_close_timeout=timedelta(
                        seconds=request.timeout + settings.timeout_eval_scoring_seconds
                    ),
                    # Repeating this activity could submit another answer run.
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
            except ActivityError as error:
                result = {
                    "case_id": case.case_id,
                    "output": {"status": "FAILED", "error": str(error.cause)},
                    "evaluators": {},
                }
            result["case"] = case.model_dump(mode="json")
            results.append(result)
        return results
