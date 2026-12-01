"""Dataset loading, answer execution, and retrieval scoring for the eval worker."""

import asyncio
from collections.abc import Mapping
from dataclasses import asdict
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from temporalio import activity
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import ApplicationError

from apps.agent.models import AnswerRequest, OracleRequest
from apps.agent.runtimes import (
    AgentLoopWorkflow,
    OracleWorkflow,
    PipelineWorkflow,
    PlanExecuteWorkflow,
)
from apps.evals.datasets.dataset import load_cases, local_dataset_path, select_cases
from apps.evals.datasets.hosted_dataset import HostedDatasetService
from apps.evals.evaluators.answers import evaluate_correctness
from apps.evals.evaluators.retrieval import (
    RECALL_KS,
    RETRIEVAL_METRICS,
    evaluate_retrieval,
)
from apps.evals.evaluators.search import (
    COST_METRICS,
    SEARCH_METRICS,
    evaluate_search,
)
from apps.evals.experiments import (
    experiment_item,
)
from apps.evals.models import EvalCase, EvalType, Runtime
from apps.evals.workflow import EvalCaseRequest, EvalRunRequest
from backend.config import Settings
from backend.domains.run_ids import RunIdPrefix
from backend.observability import tracing
from backend.observability.tracing import current_context, observation, observe
from backend.services.answer_synthesis.answer_synthesis import (
    AnswerSynthesisService,
    SynthesisInput,
)
from backend.services.evidence import EvidenceService


async def _evaluate_answer_correctness(case: EvalCase, output: dict) -> dict:
    if output["status"] != "COMPLETED":
        return {"reason": "Answer run did not complete."}
    answer = output["result"]
    return await evaluate_correctness(
        case, answer["short_answer"], abstained=answer.get("abstained", False)
    )


async def _evaluate_search(case: EvalCase, output: dict) -> dict:
    return evaluate_search(case, output)


EVALUATORS = [
    ("answer_correctness", _evaluate_answer_correctness),
    ("search", _evaluate_search),
]


@activity.defn(name="load_eval_cases")
@observe(
    input=lambda args: {
        "case_id": args["request"].case_id,
        "limit": args["request"].limit,
        "tags": args["request"].tags,
        "exclude_tags": args["request"].exclude_tags,
        **(
            {"hosted_dataset": args["request"].hosted_dataset}
            if args["request"].hosted_dataset is not None
            else {"dataset": args["request"].dataset}
        ),
    },
    output=lambda cases: {"count": len(cases), "case_ids": [c.case_id for c in cases]},
    session_id=lambda args: activity.info().workflow_id,
    metadata=lambda args: {
        "eval_run_id": activity.info().workflow_id,
        "answer_id": None,
    },
)
async def load_eval_cases(request: EvalRunRequest) -> list[EvalCase]:
    try:
        request.validate()
        cases = (
            await HostedDatasetService().read(request.hosted_dataset)
            if request.hosted_dataset is not None
            else load_cases(local_dataset_path(request.dataset))
        )
        return select_cases(
            cases=cases,
            case_id=request.case_id,
            limit=request.limit,
            tags=request.tags,
            exclude_tags=request.exclude_tags,
        )
    except (OSError, ValueError) as error:
        raise ApplicationError(str(error), non_retryable=True) from error


@activity.defn(name="evaluate_mcp_case")
@observe(
    "eval_case",
    trace_context=lambda _: None,
    input=lambda args: args["request"].case.model_dump(mode="json"),
    session_id=lambda args: activity.info().workflow_id,
    metadata=lambda args: {
        "eval_run_id": activity.info().workflow_id,
        "answer_id": None,
        "case_id": args["request"].case.case_id,
        "tags": args["request"].case.tags,
    },
)
async def evaluate_mcp_case(request: EvalCaseRequest) -> dict:
    case = request.case
    with experiment_item(request) as report:
        context = current_context()
        result = await _generate_answer(
            case,
            request.timeout,
            context,
            request.timeout_settings,
            runtime=request.runtime,
        )
        result["evaluators"] = await _run_evaluators(case, result["output"])
        if context:
            result["trace_id"] = context["trace_id"]
        result.update(report)
        _record_evaluation(result)
        return result


async def _run_evaluators(case: EvalCase, output: dict) -> dict:
    judgments = {}
    for evaluator_name, evaluator in EVALUATORS:
        judgments[evaluator_name] = await _evaluate_one(
            case, output, evaluator_name, evaluator
        )
    return judgments


@observe(
    name=lambda args: args["evaluator_name"],
    input=lambda args: {
        "case": args["case"].model_dump(mode="json"),
        "output": args["output"],
    },
    trace_context=lambda args: None,
    session_id=lambda args: activity.info().workflow_id,
    metadata=lambda args: {"case_id": args["case"].case_id},
)
async def _evaluate_one(case, output, evaluator_name, evaluator):
    judgment = await evaluator(case, output)
    if judgment.get("error"):
        _mark_evaluator_error("Evaluator failed")
    return judgment


def _mark_evaluator_error(message):
    instance = tracing.client()
    if instance is not None:
        instance.update_current_span(level="ERROR", status_message=message)


def _record_evaluation(result):
    instance = tracing.client()
    if instance is None:
        return
    instance.update_current_span(
        metadata={
            "answer_id": result["output"].get("run_id"),
            "answer_trace_id": result.get("answer_trace_id"),
        }
    )
    for name, judgment in result["evaluators"].items():
        for metric, value in judgment.items():
            if (
                metric == "correctness"
                or metric in RETRIEVAL_METRICS
                or metric in SEARCH_METRICS + COST_METRICS
            ) and isinstance(value, (int, float)):
                instance.score_current_span(
                    name=metric,
                    value=value,
                    data_type="NUMERIC",
                    comment=judgment.get("reason"),
                )
        if judgment.get("error"):
            _mark_evaluator_error(f"{name} evaluator failed")
    if result["output"]["status"] != "COMPLETED":
        _mark_evaluator_error(result["output"]["status"])


def gold_paragraphs(case: EvalCase) -> list[tuple[str, int]]:
    """Paragraphs of the case's first evidence set, in evidence order."""
    if not case.evidence_sets:
        raise ApplicationError(
            f"{case.case_id} has no gold evidence for an oracle run",
            non_retryable=True,
        )
    pairs = []
    for evidence in case.evidence_sets[0]:
        for paragraph_id in range(
            evidence.start_paragraph_id, evidence.end_paragraph_id + 1
        ):
            pair = (evidence.wikipedia_id, paragraph_id)
            if pair not in pairs:
                pairs.append(pair)
    return pairs


def _pipeline_request(case: EvalCase, **common) -> AnswerRequest:
    return AnswerRequest(case.question, **common)


def _oracle_request(case: EvalCase, **common) -> OracleRequest:
    return OracleRequest(case.question, gold_paragraphs=gold_paragraphs(case), **common)


# The one place a runtime is chosen: its workflow and how a case becomes its input.
RUNTIMES = {
    Runtime.PIPELINE: (PipelineWorkflow.run, _pipeline_request),
    Runtime.ORACLE: (OracleWorkflow.run, _oracle_request),
    Runtime.PLAN_EXECUTE: (PlanExecuteWorkflow.run, _pipeline_request),
    Runtime.AGENT_LOOP: (AgentLoopWorkflow.run, _pipeline_request),
}


async def _generate_answer(
    case,
    timeout,
    eval_context,
    timeout_settings=None,
    *,
    runtime=Runtime.PIPELINE,
):
    """Run the answer directly; stable IDs prevent duplicate submissions."""
    info = activity.info()
    run_id = (
        RunIdPrefix.ANSWER_EVAL
        + uuid5(
            NAMESPACE_URL,
            f"{info.workflow_id}/{info.workflow_run_id}/{info.activity_id}",
        ).hex
    )
    trace_id = (eval_context or {}).get("trace_id") or uuid5(NAMESPACE_URL, run_id).hex
    started = asyncio.get_running_loop().time()
    output = {"run_id": run_id, "status": "TIMEOUT"}
    # Keep answer generations in the experiment trace for native cost aggregation.
    with observation(
        "answer",
        input=case.question,
        trace_context=eval_context or {"trace_id": trace_id},
        session_id=info.workflow_id,
        metadata={
            "answer_id": run_id,
            "eval_run_id": info.workflow_id,
            "eval_trace_id": (eval_context or {}).get("trace_id"),
            "case_id": case.case_id,
        },
    ) as span:
        try:
            async with asyncio.timeout(timeout):
                client = await Client.connect(Settings().temporal_address)
                run, make_request = RUNTIMES[runtime]
                handle = await client.start_workflow(
                    run,
                    make_request(
                        case,
                        limit=10,
                        corpus=case.corpus,
                        timeout_settings=timeout_settings,
                        trace_context=current_context(),
                        session_id=info.workflow_id,
                    ),
                    id=run_id,
                    task_queue="kilt-answers",
                    execution_timeout=timedelta(seconds=timeout),
                )
                answer = await handle.result()
                output.update(status="COMPLETED", result=asdict(answer))
        except TimeoutError:
            pass
        except WorkflowFailureError as error:
            output.update(status="FAILED", error=str(error.cause))
        if span is not None:
            span.update(output=output)
    return {
        "case_id": case.case_id,
        "output": output,
        "answer_trace_id": trace_id if eval_context else None,
        "elapsed_seconds": asyncio.get_running_loop().time() - started,
        "evaluators": {},
    }


class RetrievalEvalActivities:
    def __init__(
        self,
        evidence_services: Mapping[str, EvidenceService],
        synthesis_service: AnswerSynthesisService,
    ):
        self.evidence_services = evidence_services
        self.synthesis_service = synthesis_service

    async def _synthesis_passages(self, question, evidences, limit):
        """Prepare synthesis input as if retrieval had returned only the top k."""
        passages = {}
        for k in RECALL_KS:
            if k > limit:
                break
            prepared = await self.synthesis_service.prepare_input(
                SynthesisInput(question, evidences=evidences[:k])
            )
            passages[k] = {
                (p.wikipedia_id, p.paragraph_id) for p in prepared.citation_paragraphs()
            }
        return passages

    @activity.defn(name="evaluate_retrieval_case")
    @observe(
        "retrieval_eval_case",
        trace_context=lambda _: None,
        input=lambda args: args["request"].case.model_dump(mode="json"),
        session_id=lambda args: activity.info().workflow_id,
        metadata=lambda args: {
            "eval_run_id": activity.info().workflow_id,
            "case_id": args["request"].case.case_id,
            "eval_type": EvalType.RETRIEVAL,
            "retrieval_limit": args["request"].retrieval_limit,
        },
    )
    async def evaluate(self, request: EvalCaseRequest) -> dict:
        case = request.case
        context = current_context()
        service = self.evidence_services[case.corpus]
        with experiment_item(request) as report:
            started = asyncio.get_running_loop().time()
            async with asyncio.timeout(request.timeout):
                evidences = await service.asearch_evidences(
                    case.question, request.retrieval_limit
                )
            elapsed = asyncio.get_running_loop().time() - started
            synthesis_passages = await self._synthesis_passages(
                case.question, evidences, request.retrieval_limit
            )
            candidates = {
                "ranked_page_ids": [e.wikipedia_id for e in evidences],
                "limit": request.retrieval_limit,
                "corpus_version": service.corpus_version,
                "synthesis_service": type(self.synthesis_service).__name__,
                "passage_ranker": (
                    ranker.name
                    if (
                        ranker := getattr(
                            self.synthesis_service, "passage_ranker", None
                        )
                    )
                    else None
                ),
            }
            result = {
                "case_id": case.case_id,
                "output": {"status": "COMPLETED", "result": candidates},
                "evaluators": {
                    "retrieval_recall_at_k": evaluate_retrieval(
                        case, candidates, synthesis_passages
                    )
                },
                "elapsed_seconds": elapsed,
                **report,
            }
            if context:
                result["trace_id"] = context["trace_id"]
            _record_evaluation(result)
            return result
