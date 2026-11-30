"""Oracle runtime: skip search and synthesize from the gold paragraphs only."""

from collections.abc import Mapping

from temporalio import activity, workflow

from apps.agent.runtimes.steps import answer_from_evidence, retrieve

with workflow.unsafe.imports_passed_through():
    from apps.agent.models import AnswerResult, ArticleEvidence, OracleRequest
    from backend.config import Settings
    from backend.observability.tracing import observe
    from backend.services.evidence import EvidenceService


@workflow.defn
class OracleWorkflow:
    """Skip search: synthesize from the gold paragraphs only."""

    @workflow.run
    async def run(self, request: OracleRequest) -> AnswerResult:
        settings = Settings.from_timeout_snapshot(request.timeout_settings)
        request.validate()
        evidences = await retrieve("retrieve_gold_evidence", request, settings)
        return await answer_from_evidence(request, evidences, settings, [])


class OracleActivities:
    def __init__(self, evidence_services: Mapping[str, EvidenceService]):
        self.evidence_services = evidence_services

    @activity.defn(name="retrieve_gold_evidence")
    @observe(as_type="retriever")
    async def aretrieve_gold(self, request: OracleRequest) -> list[ArticleEvidence]:
        request.validate()
        return await self.evidence_services[request.corpus].agold_evidences(
            [tuple(pair) for pair in request.gold_paragraphs]
        )
