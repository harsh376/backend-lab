import asyncio

from elasticsearch import AsyncElasticsearch
from temporalio.client import Client
from temporalio.worker import Worker

from apps.agent.runtimes import (
    AgentLoopWorkflow,
    OracleWorkflow,
    PipelineWorkflow,
    PlanExecuteWorkflow,
)
from apps.agent.runtimes.agent_loop_runtime import AgentLoopActivities
from apps.agent.runtimes.oracle_runtime import OracleActivities
from apps.agent.runtimes.plan_execute_runtime import PlanExecuteActivities
from apps.agent.runtimes.steps import StepActivities
from backend.config import Settings
from backend.observability.tracing import client as telemetry_client
from backend.observability.tracing import observation
from backend.services.agent_loop.agent_loop import AgentLoopService
from backend.services.answer_synthesis.answer_synthesis import (
    create_synthesis_service,
)
from backend.services.corpora import create_evidence_services
from backend.services.planning.planning import PlanningService

TASK_QUEUE = "kilt-answers"


async def main() -> None:
    settings = Settings()
    client = await Client.connect(settings.temporal_address)
    async with AsyncElasticsearch(settings.elasticsearch_url) as es:
        evidence_services = create_evidence_services(es, settings)
        steps = StepActivities(
            evidence_services,
            create_synthesis_service(settings, observation_factory=observation),
        )
        oracle = OracleActivities(evidence_services)
        plan_execute = PlanExecuteActivities(
            PlanningService(settings, observation_factory=observation)
        )
        agent_loop = AgentLoopActivities(
            AgentLoopService(settings, observation_factory=observation)
        )
        worker = Worker(
            client,
            task_queue=TASK_QUEUE,
            workflows=[
                PipelineWorkflow,
                OracleWorkflow,
                PlanExecuteWorkflow,
                AgentLoopWorkflow,
            ],
            activities=[
                steps.aretrieve,
                steps.aquote_synthesis,
                steps.agenerate,
                steps.arecord_result,
                oracle.aretrieve_gold,
                plan_execute.aquote_plan,
                plan_execute.aplan,
                agent_loop.aquote_turn,
                agent_loop.aquote_worst_answer,
                agent_loop.acheck_context,
                agent_loop.aturn,
                agent_loop.afuse,
            ],
            # Activities are coroutines on the event loop, so bound them here
            # rather than by a thread pool size.
            max_concurrent_activities=8,
        )
        try:
            await worker.run()
        finally:
            telemetry = telemetry_client()
            if telemetry is not None:
                await asyncio.to_thread(telemetry.flush)


if __name__ == "__main__":
    asyncio.run(main())
