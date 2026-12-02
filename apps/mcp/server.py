import json
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

from mcp.server import MCPServer
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import WorkflowAlreadyStartedError

from apps.agent.models import AnswerRequest, AnswerResult
from apps.agent.runtimes import AgentLoopWorkflow
from apps.evals.datasets.hosted_dataset import HostedDatasetService, ScoreFilter
from apps.evals.models import (
    EvalRunResponse,
    EvalType,
    LocalDataset,
    Runtime,
    VerificationTag,
)
from apps.evals.workflow import TASK_QUEUE as EVAL_TASK_QUEUE
from apps.evals.workflow import EvalRunRequest, EvalWorkflow
from apps.mcp.sessions import chat_session
from backend.config import Settings
from backend.domains.indexes import IndexName
from backend.domains.run_ids import RunIdPrefix, has_prefix
from backend.observability.tracing import client as telemetry_client
from backend.observability.tracing import (
    current_context,
    current_session_id,
    observe,
    update_metadata,
)

mcp = MCPServer("Evidence-backed answers", middleware=[chat_session])


async def temporal_client() -> Client:
    return await Client.connect(Settings().temporal_address)


@mcp.tool()
@observe(
    reuse_current=True,
    as_type="tool",
    input=lambda args: args["question"],
    output=lambda result: result["run_id"],
)
async def answer(
    question: str,
    limit: int = 5,
    budget_usd: float | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Start an agent-loop answer run over the MuSiQue corpus.

    Optionally limit model spend with budget_usd.
    limit selects candidate articles (1–100, default 5). Synthesis uses
    selected passages within the configured context budget.
    Poll get_answer for its result and per-call budget reservations.
    Retry with the same idempotency_key and arguments to reuse a run. Keys are
    shared within the Temporal namespace and expire with workflow retention.
    """
    settings = Settings()
    request = AnswerRequest(
        question,
        limit,
        budget_usd=budget_usd,
        timeout_settings=settings.timeout_snapshot(),
        corpus=IndexName.MUSIQUE,
    )
    request.validate()
    run_id = f"{RunIdPrefix.ANSWER}{uuid4()}"
    start_options = {}
    fingerprint = None
    if idempotency_key is not None:
        run_id, fingerprint, start_options = _idempotent_start_options(
            idempotency_key, request
        )
    update_metadata({"answer_id": run_id})
    request.trace_context = current_context()
    request.session_id = current_session_id()
    client = await temporal_client()
    try:
        await client.start_workflow(
            AgentLoopWorkflow.run,
            request,
            id=run_id,
            task_queue="kilt-answers",
            **start_options,
        )
    except WorkflowAlreadyStartedError:
        if fingerprint is None:
            raise
        return await _existing_answer(client, run_id, fingerprint)
    return {"run_id": run_id, "status": "RUNNING"}


def _idempotent_start_options(
    key: str, request: AnswerRequest
) -> tuple[str, str, dict]:
    """Validate the key and prepare a stable workflow ID and duplicate policies."""
    if not key.strip() or len(key) > 256:
        raise ValueError("idempotency_key must contain 1 to 256 characters")
    key_hash = sha256(key.encode()).hexdigest()
    run_id = f"{RunIdPrefix.ANSWER}idem-{key_hash}"
    fingerprint = _request_fingerprint(request)
    start_options = {
        "id_reuse_policy": WorkflowIDReusePolicy.REJECT_DUPLICATE,
        "id_conflict_policy": WorkflowIDConflictPolicy.FAIL,
        "memo": {"answer_request_sha256": fingerprint},
    }
    return run_id, fingerprint, start_options


def _request_fingerprint(request: AnswerRequest) -> str:
    """Hash answer arguments, excluding per-submission tracing context."""
    payload = {
        "question": request.question,
        "limit": request.limit,
        "budget_usd": request.budget_usd,
        "corpus": request.corpus,
        "runtime": Runtime.AGENT_LOOP,
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def _existing_answer(client: Client, run_id: str, fingerprint: str) -> dict:
    """Return an existing run only when its original arguments match."""
    description = await client.get_workflow_handle(run_id).describe()
    memo = await description.memo()
    if memo.get("answer_request_sha256") != fingerprint:
        raise ValueError(
            "idempotency_key was already used with different arguments"
        ) from None
    return {"run_id": run_id, "status": description.status.name}


@mcp.tool()
@observe(
    reuse_current=True,
    as_type="tool",
    metadata=lambda args: {"answer_id": args["run_id"]},
    input=lambda args: args["run_id"],
    output=lambda result: (
        "\n\n".join(
            text
            for text in (
                result["result"]["short_answer"],
                result["result"]["explanation"],
            )
            if text
        )
        if "result" in result
        else result["status"]
    ),
)
async def get_answer(run_id: str) -> dict:
    """Return run status and, on completion, answer text and original citations."""
    if not has_prefix(run_id, RunIdPrefix.ANSWER):
        raise ValueError("invalid answer run ID")
    return await _get_answer(run_id)


async def _get_answer(run_id: str) -> dict:
    client = await temporal_client()
    handle = client.get_workflow_handle(run_id, result_type=AnswerResult)
    description = await handle.describe()
    result = {"run_id": run_id, "status": description.status.name}
    if description.status == WorkflowExecutionStatus.COMPLETED:
        answer_result = await handle.result()
        result["result"] = asdict(answer_result)
        if answer_result.budget is not None:
            result["result"]["budget"]["overrun_usd"] = answer_result.budget.overrun_usd
    return result


@mcp.tool()
@observe(reuse_current=True, as_type="tool")
async def run_evals(
    case_id: str | None = None,
    limit: int | None = 3,
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    timeout: float | None = None,
    experiment_name: str | None = None,
    hosted_dataset: str | None = None,
    dataset: LocalDataset = LocalDataset.KILT_V1,
    runtime: Runtime = Runtime.PIPELINE,
) -> dict:
    """Start dataset evals through PipelineWorkflow directly. Poll get_evals.

    Set hosted_dataset to load a hosted Langfuse dataset; otherwise dataset
    selects a bundled local dataset: kilt-v1 (default) or musique-v1; each
    dataset is answered from its own corpus (kilt or musique index).
    runtime picks the answer workflow: pipeline (one search), oracle (skips
    search and answers from each case's gold paragraphs, a ceiling for
    retrieval improvements), plan_execute (plans a graph of search and
    answer calls, runs it, then synthesizes) or agent_loop (one search or
    answer per turn, deciding after each result).
    limit defaults to three cases for either source; pass None for all eligible cases.
    Use case_id to select an item, or tags to filter metadata.
    Pass tags=[] to disable tag filtering. Hosted datasets default to no tag filter.
    exclude_tags drops cases with any listed tag (e.g. time_sensitive);
    cases tagged rejected are always excluded.
    Each case has independent, linked eval and answer traces.
    timeout bounds each answer workflow. Its default is read from Settings
    at submission time.
    Set experiment_name for a readable Langfuse label; omitted uses Temporal IDs.
    """
    settings = Settings()
    request = EvalRunRequest(
        case_id=case_id,
        limit=limit,
        tags=([VerificationTag.PAGE_VERIFIED] if hosted_dataset is None else [])
        if tags is None
        else tags,
        exclude_tags=exclude_tags or [],
        timeout=settings.timeout_answer_eval_seconds if timeout is None else timeout,
        timeout_settings=settings.timeout_snapshot(),
        experiment_name=experiment_name,
        hosted_dataset=hosted_dataset,
        dataset=dataset,
        runtime=runtime,
        trace_context=current_context(),
    )
    return await _start_evals(request)


@mcp.tool()
@observe(reuse_current=True, as_type="tool")
async def run_retrieval_evals(
    case_id: str | None = None,
    limit: int | None = 3,
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    timeout: float | None = None,
    experiment_name: str | None = None,
    hosted_dataset: str | None = None,
    retrieval_limit: int = 100,
    dataset: LocalDataset = LocalDataset.KILT_V1,
) -> dict:
    """Evaluate production article retrieval without answer generation or a judge.

    Poll get_evals for recall@5/10/50/100 and per-case ranked Wikipedia IDs.
    retrieval_limit selects articles per query (1–100); only cutoffs at or below
    that limit are scored. limit selects dataset cases (default 3; None for all).
    Uses the same local/hosted datasets and filters as run_evals: local cases
    default to page_verified; hosted cases have no default tag filter.
    exclude_tags drops cases with any listed tag.
    dataset selects a bundled local dataset (kilt-v1 or musique-v1).
    Requires the eval worker and Elasticsearch; no answer worker is needed.
    """
    settings = Settings()
    request = EvalRunRequest(
        case_id=case_id,
        limit=limit,
        tags=([VerificationTag.PAGE_VERIFIED] if hosted_dataset is None else [])
        if tags is None
        else tags,
        exclude_tags=exclude_tags or [],
        timeout=settings.timeout_retrieval_eval_seconds if timeout is None else timeout,
        timeout_settings=settings.timeout_snapshot(),
        experiment_name=experiment_name,
        hosted_dataset=hosted_dataset,
        dataset=dataset,
        trace_context=current_context(),
        eval_type=EvalType.RETRIEVAL,
        retrieval_limit=retrieval_limit,
    )
    request.validate()
    return await _start_evals(request)


async def _start_evals(request: EvalRunRequest) -> dict:
    client = await Client.connect(
        Settings().temporal_address, data_converter=pydantic_data_converter
    )
    prefix = (
        RunIdPrefix.RETRIEVAL_EVAL
        if request.eval_type == EvalType.RETRIEVAL
        else RunIdPrefix.EVAL
    )
    run_id = f"{prefix}{uuid4()}"
    update_metadata({"eval_run_id": run_id})
    await client.start_workflow(
        EvalWorkflow.run,
        request,
        id=run_id,
        task_queue=EVAL_TASK_QUEUE,
        memo={"eval_name": request.experiment_name},
    )
    return {"run_id": run_id, "status": "RUNNING"}


@mcp.tool()
@observe(
    reuse_current=True,
    as_type="tool",
    metadata=lambda args: {"eval_run_id": args["run_id"]},
)
async def get_evals(run_id: str) -> EvalRunResponse:
    """Return eval status and completed per-case outputs, scores and trace IDs."""
    return await HostedDatasetService().read_eval(run_id)


@mcp.tool()
@observe(reuse_current=True, as_type="tool")
async def create_dataset_from_eval(
    eval_name: str, score_filters: list[ScoreFilter], dataset_name: str
) -> dict:
    """Create a hosted Langfuse dataset from scored cases in a completed eval.

    eval_name is the experiment_name passed to run_evals or run_retrieval_evals.
    Duplicate names
    are rejected; use unique experiment names. Filters use AND semantics;
    missing/non-numeric scores never match. Each filter
    has name (evaluator key), operator (eq/ne/lt/lte/gt/gte), value, and optional
    score_field (default correctness). Original inputs and references are copied.
    No matches creates no dataset. Retry identical arguments after partial errors;
    existing dataset names are accepted only for the same run and filters.
    """
    return await HostedDatasetService().create_from_eval(
        eval_name, score_filters, dataset_name
    )


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="MCP entrypoint for PipelineWorkflow")
    parser.add_argument(
        "--transport", choices=("stdio", "streamable-http"), default="stdio"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    # Install the tracer provider before the SDK opens its first request span.
    telemetry_client()
    if args.transport == "stdio":
        mcp.run()
    else:
        mcp.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
