import json
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from temporalio.client import WorkflowExecutionStatus

from apps.agent.models import AnswerRequest, AnswerResult, Paragraph
from apps.agent.runtimes import AgentLoopWorkflow
from apps.mcp import server
from backend.config import Settings


async def test_mcp_answer_protocol(monkeypatch):
    paragraph = Paragraph("v:1:0", "v", "1", 0, "Title", "Evidence")
    handle = Mock()
    handle.describe = AsyncMock(
        return_value=Mock(status=WorkflowExecutionStatus.RUNNING)
    )
    handle.result = AsyncMock(
        return_value=AnswerResult("Evidence", "quote", [paragraph])
    )
    client = Mock()
    client.start_workflow = AsyncMock()
    client.get_workflow_handle.return_value = handle
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr(server, "temporal_client", connect)

    async with (
        create_client_server_memory_streams() as (
            client_streams,
            server_streams,
        ),
        anyio.create_task_group() as tasks,
    ):
        lowlevel = server.mcp._lowlevel_server
        tasks.start_soon(
            lowlevel.run,
            *server_streams,
            lowlevel.create_initialization_options(),
        )
        async with ClientSession(*client_streams) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {tool.name for tool in tools.tools} == {
                "answer",
                "get_answer",
                "run_evals",
                "run_retrieval_evals",
                "get_evals",
                "create_dataset_from_eval",
            }

            invalid = await session.call_tool("answer", {"question": " "})
            assert invalid.is_error
            connect.assert_not_awaited()

            started = await session.call_tool("answer", {"question": "question"})
            assert not started.is_error
            run = json.loads(started.content[0].text)
            client.start_workflow.assert_awaited_once_with(
                AgentLoopWorkflow.run,
                AnswerRequest(
                    "question",
                    5,
                    timeout_settings=Settings().timeout_snapshot(),
                    corpus="musique",
                ),
                id=run["run_id"],
                task_queue="kilt-answers",
            )
            pending = await session.call_tool("get_answer", {"run_id": run["run_id"]})
            assert json.loads(pending.content[0].text)["status"] == "RUNNING"
            handle.result.assert_not_awaited()

            handle.describe.return_value.status = WorkflowExecutionStatus.COMPLETED
            completed = await session.call_tool("get_answer", {"run_id": run["run_id"]})
            result = json.loads(completed.content[0].text)["result"]
            assert result["short_answer"] == "Evidence"
            assert result["citations"][0]["paragraph_ref"] == paragraph.paragraph_ref

            handle.describe.return_value.status = WorkflowExecutionStatus.FAILED
            failed = await session.call_tool("get_answer", {"run_id": run["run_id"]})
            assert json.loads(failed.content[0].text)["status"] == "FAILED"
            assert handle.result.await_count == 1

            monkeypatch.setattr(server.Client, "connect", connect)
            client.start_workflow.reset_mock()
            retrieval = await session.call_tool(
                "run_retrieval_evals", {"limit": 2, "retrieval_limit": 50}
            )
            assert not retrieval.is_error
            retrieval_run = json.loads(retrieval.content[0].text)
            assert retrieval_run["run_id"].startswith("eval-retrieval-")
            request = client.start_workflow.call_args.args[1]
            assert request.eval_type == "retrieval"
            assert request.retrieval_limit == 50
            assert request.limit == 2
        tasks.cancel_scope.cancel()


async def test_temporal_client_uses_settings(monkeypatch):
    monkeypatch.setenv("TEMPORAL_ADDRESS", "custom-temporal:7233")
    connect = AsyncMock()
    monkeypatch.setattr(server.Client, "connect", connect)

    assert await server.temporal_client() is connect.return_value
    connect.assert_awaited_once_with("custom-temporal:7233")


@pytest.mark.parametrize(
    "arguments, expected",
    [
        (["server"], {}),
        (
            [
                "server",
                "--transport",
                "streamable-http",
                "--host",
                "0.0.0.0",
                "--port",
                "8001",
            ],
            {"transport": "streamable-http", "host": "0.0.0.0", "port": 8001},
        ),
    ],
)
def test_tracing_initialized_before_serving(monkeypatch, arguments, expected):
    monkeypatch.setattr("sys.argv", arguments)
    calls = []
    monkeypatch.setattr(server, "telemetry_client", lambda: calls.append("tracing"))

    def run(**kwargs):
        assert calls == ["tracing"]
        assert kwargs == expected
        calls.append("serving")

    monkeypatch.setattr(server.mcp, "run", run)
    server.main()
    assert calls == ["tracing", "serving"]


@pytest.mark.parametrize("status", list(WorkflowExecutionStatus))
async def test_idempotent_retry_returns_existing_run(monkeypatch, status):
    from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
    from temporalio.exceptions import WorkflowAlreadyStartedError

    client = Mock()
    client.start_workflow = AsyncMock()
    monkeypatch.setattr(server, "temporal_client", AsyncMock(return_value=client))
    first = await server.answer("question", idempotency_key="eval:run:case")
    options = client.start_workflow.call_args.kwargs
    assert options["id_reuse_policy"] == WorkflowIDReusePolicy.REJECT_DUPLICATE
    assert options["id_conflict_policy"] == WorkflowIDConflictPolicy.FAIL
    assert "eval:run:case" not in first["run_id"]
    description = Mock(status=status)
    description.memo = AsyncMock(return_value=options["memo"])
    client.get_workflow_handle.return_value.describe = AsyncMock(
        return_value=description
    )
    client.start_workflow.side_effect = WorkflowAlreadyStartedError(
        first["run_id"], "AgentLoopWorkflow"
    )
    retry = await server.answer("question", idempotency_key="eval:run:case")
    assert retry == {"run_id": first["run_id"], "status": status.name}
    assert client.start_workflow.call_args.kwargs["id"] == first["run_id"]
    with pytest.raises(ValueError, match="different arguments"):
        await server.answer("different", idempotency_key="eval:run:case")
    with pytest.raises(ValueError, match="different arguments"):
        await server.answer("question", limit=3, idempotency_key="eval:run:case")
    with pytest.raises(ValueError, match="different arguments"):
        await server.answer("question", budget_usd=0.1, idempotency_key="eval:run:case")


@pytest.mark.parametrize("key", ["", "   ", "x" * 257])
async def test_invalid_idempotency_key_does_not_connect(monkeypatch, key):
    connect = AsyncMock()
    monkeypatch.setattr(server, "temporal_client", connect)
    with pytest.raises(ValueError, match="idempotency_key"):
        await server.answer("question", idempotency_key=key)
    connect.assert_not_awaited()


async def test_unkeyed_submissions_remain_independent(monkeypatch):
    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server, "temporal_client", AsyncMock(return_value=client))
    first = await server.answer("question")
    second = await server.answer("question")
    assert first["run_id"] != second["run_id"]


async def test_evals_tools_start_and_read(monkeypatch):
    client = Mock(start_workflow=AsyncMock())
    handle = Mock(
        describe=AsyncMock(return_value=Mock(status=WorkflowExecutionStatus.COMPLETED)),
        result=AsyncMock(return_value=[{"case_id": "case", "evaluators": {}}]),
    )
    client.get_workflow_handle.return_value = handle
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr(server.Client, "connect", connect)
    started = await server.run_evals(
        limit=2,
        timeout=30,
        experiment_name="BM25 baseline",
    )
    invocation = client.start_workflow.call_args
    assert invocation.args[0] == server.EvalWorkflow.run
    assert invocation.args[1].experiment_name == "BM25 baseline"
    assert invocation.args[1].limit == 2
    assert invocation.args[1].timeout == 30
    assert invocation.kwargs["task_queue"] == "kilt-evals"
    result = await server.get_evals(started["run_id"])
    assert result["results"] == await handle.result()
    assert result["coverage"] == {
        "total": 1,
        "completed": 0,
        "failed": 1,
        "correctness_scored": 0,
        "correctness_skipped": 1,
    }
    handle.result.return_value[0].update(
        experiment_id="experiment", experiment_url="https://example.com/results"
    )
    linked = await server.get_evals(started["run_id"])
    assert linked["experiment_id"] == "experiment"
    assert linked["experiment_url"] == "https://example.com/results"
    with pytest.raises(ValueError):
        await server.get_evals("answer-invalid")
    await server.run_evals(timeout=0)
    assert client.start_workflow.call_args.args[1].timeout == 0


@pytest.mark.parametrize("tags", [None, []])
async def test_evals_default_selection(monkeypatch, tags):
    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server.Client, "connect", AsyncMock(return_value=client))
    if tags is None:
        await server.run_evals()
    else:
        await server.run_evals(tags=tags)
    request = client.start_workflow.call_args.args[1]
    assert request.limit == 3
    assert request.tags == (["page_verified"] if tags is None else [])


async def test_hosted_evals_default_limit_without_tag_filter(monkeypatch):
    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server.Client, "connect", AsyncMock(return_value=client))
    await server.run_evals(hosted_dataset="basline-v5-errors")
    request = client.start_workflow.call_args.args[1]
    assert request.hosted_dataset == "basline-v5-errors"
    assert request.limit == 3
    assert request.tags == []
    await server.run_evals(hosted_dataset="errors", limit=2, tags=["retrieval"])
    request = client.start_workflow.call_args.args[1]
    assert request.limit == 2
    assert request.tags == ["retrieval"]


@pytest.mark.parametrize("hosted_dataset", [None, "errors"])
@pytest.mark.parametrize("limit", [None, 2, 3])
async def test_retrieval_evals_share_dataset_selection(
    monkeypatch, hosted_dataset, limit
):
    client = Mock(start_workflow=AsyncMock())
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr(server.Client, "connect", connect)
    started = await server.run_retrieval_evals(
        hosted_dataset=hosted_dataset,
        limit=limit,
        retrieval_limit=50,
        experiment_name="retrieval-baseline",
    )
    invocation = client.start_workflow.call_args
    assert invocation.args[0] == server.EvalWorkflow.run
    request = invocation.args[1]
    assert request.eval_type == "retrieval"
    assert request.retrieval_limit == 50
    assert request.limit == limit
    assert request.hosted_dataset == hosted_dataset
    assert request.tags == (["page_verified"] if hosted_dataset is None else [])
    assert invocation.kwargs["memo"] == {"eval_name": "retrieval-baseline"}
    assert started["run_id"].startswith("eval-retrieval-")
    assert invocation.kwargs["task_queue"] == "kilt-evals"


async def test_retrieval_evals_defaults_and_explicit_filters(monkeypatch):
    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server.Client, "connect", AsyncMock(return_value=client))
    await server.run_retrieval_evals()
    request = client.start_workflow.call_args.args[1]
    assert request.limit == 3
    assert request.retrieval_limit == 100
    await server.run_retrieval_evals(case_id="one", tags=[], timeout=10)
    request = client.start_workflow.call_args.args[1]
    assert request.tags == []
    assert request.case_id == "one"
    assert request.timeout == 10


@pytest.mark.parametrize(
    "kwargs",
    [{"retrieval_limit": 0}, {"retrieval_limit": 101}, {"limit": 0}, {"timeout": 0}],
)
async def test_invalid_retrieval_evals_do_not_submit_work(monkeypatch, kwargs):
    connect = AsyncMock()
    monkeypatch.setattr(server.Client, "connect", connect)
    with pytest.raises(ValueError):
        await server.run_retrieval_evals(**kwargs)
    connect.assert_not_awaited()


async def test_create_dataset_from_eval_delegates_to_service(monkeypatch):
    from apps.evals.datasets.hosted_dataset import ScoreFilter

    create = AsyncMock(return_value={"status": "COMPLETED"})
    monkeypatch.setattr(server.HostedDatasetService, "create_from_eval", create)
    filters = [ScoreFilter(name="answer_correctness", value=0)]
    assert await server.create_dataset_from_eval("test-v5", filters, "errors") == {
        "status": "COMPLETED"
    }
    create.assert_awaited_once_with("test-v5", filters, "errors")


@pytest.mark.parametrize("hosted_dataset", [None, "errors"])
@pytest.mark.parametrize("limit", [None, 1, 5])
async def test_eval_limit_passes_through_for_either_source(
    monkeypatch, hosted_dataset, limit
):
    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server.Client, "connect", AsyncMock(return_value=client))
    await server.run_evals(hosted_dataset=hosted_dataset, limit=limit)
    assert client.start_workflow.call_args.args[1].limit == limit


async def test_budget_forwarded_by_mcp(monkeypatch):
    from apps.mcp import server

    client = Mock(start_workflow=AsyncMock())
    monkeypatch.setattr(server, "temporal_client", AsyncMock(return_value=client))
    await server.answer("question", budget_usd=0.05)
    assert client.start_workflow.call_args.args[1].budget_usd == 0.05


async def test_computed_overrun_is_returned_by_mcp(monkeypatch):
    from temporalio.client import WorkflowExecutionStatus

    from apps.mcp import server
    from backend.budget import BudgetReport, Reservation

    report = BudgetReport(0.1)
    report.reserve("synthesis", Reservation("model", 10, 0.08))
    assert report.overrun_usd == 0
    report.reconcile(0.12)
    answer = AnswerResult("answer", "explanation", budget=report)
    handle = Mock(
        describe=AsyncMock(return_value=Mock(status=WorkflowExecutionStatus.COMPLETED)),
        result=AsyncMock(return_value=answer),
    )
    client = Mock()
    client.get_workflow_handle.return_value = handle
    monkeypatch.setattr(server, "temporal_client", AsyncMock(return_value=client))
    result = await server.get_answer("answer-test")
    assert result["result"]["budget"]["overrun_usd"] == pytest.approx(0.02)


async def test_mcp_polling(monkeypatch):
    from temporalio.client import WorkflowExecutionStatus

    from apps.mcp import server

    handle = Mock()
    handle.describe = AsyncMock(
        return_value=Mock(status=WorkflowExecutionStatus.RUNNING)
    )
    handle.result = AsyncMock(return_value=AnswerResult("evidence", "quote"))
    client = Mock()
    client.get_workflow_handle.return_value = handle
    client.start_workflow = AsyncMock()
    monkeypatch.setattr(server, "temporal_client", AsyncMock(return_value=client))
    started = await server.answer("question")
    assert started["status"] == "RUNNING"
    pending = await server.get_answer(started["run_id"])
    assert "result" not in pending
    handle.result.assert_not_awaited()
    handle.describe.return_value.status = WorkflowExecutionStatus.COMPLETED
    completed = await server.get_answer(started["run_id"])
    assert completed["result"]["short_answer"] == "evidence"
