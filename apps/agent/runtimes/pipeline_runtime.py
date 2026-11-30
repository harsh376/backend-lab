"""Pipeline runtime: search once with the question, then synthesize."""

from temporalio import workflow

from apps.agent.runtimes.steps import answer_from_evidence, retrieve, search_step

with workflow.unsafe.imports_passed_through():
    from apps.agent.models import AnswerRequest, AnswerResult
    from backend.config import Settings


@workflow.defn
class PipelineWorkflow:
    """Search once with the question, then synthesize."""

    @workflow.run
    async def run(self, request: AnswerRequest) -> AnswerResult:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        request.validate()
        evidences = await retrieve("retrieve_answer_evidence", request, settings)
        return await answer_from_evidence(
            request, evidences, settings, [search_step(request.question, evidences)]
        )


if __name__ == "__main__":
    import asyncio
    import json
    from dataclasses import asdict
    from uuid import uuid4

    from temporalio.client import Client

    from backend.config import Settings
    from backend.domains.run_ids import RunIdPrefix

    async def main(question: str) -> None:
        client = await Client.connect(Settings().temporal_address)
        result = await client.execute_workflow(
            PipelineWorkflow.run,
            AnswerRequest(question),
            id=f"{RunIdPrefix.ANSWER}{uuid4()}",
            task_queue="kilt-answers",
        )
        print(json.dumps(asdict(result), indent=2, ensure_ascii=False))

    asyncio.run(main("who wrote the song photograph by ringo starr"))
