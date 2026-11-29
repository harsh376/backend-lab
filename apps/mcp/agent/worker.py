import asyncio

from elasticsearch import AsyncElasticsearch
from temporalio.client import Client
from temporalio.worker import Worker

from apps.mcp.agent.activities import AnswerActivities
from apps.mcp.agent.workflow import AnswerWorkflow
from apps.mcp.telemetry import client as telemetry_client
from apps.mcp.telemetry import observation
from backend.config import Settings
from backend.services.answer_synthesis.answer_synthesis import (
    create_synthesis_service,
)
from backend.services.corpora import create_evidence_services

TASK_QUEUE = "kilt-answers"


async def main() -> None:
    settings = Settings()
    client = await Client.connect(settings.temporal_address)
    async with AsyncElasticsearch(settings.elasticsearch_url) as es:
        activities = AnswerActivities(
            evidence_services=create_evidence_services(es, settings),
            synthesis_service=create_synthesis_service(
                settings, observation_factory=observation
            ),
        )
        worker = Worker(
            client,
            task_queue=TASK_QUEUE,
            workflows=[AnswerWorkflow],
            activities=[
                activities.aretrieve,
                activities.agenerate,
                activities.aquote_synthesis,
                activities.arecord_result,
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
