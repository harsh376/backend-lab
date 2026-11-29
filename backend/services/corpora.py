"""The corpora workers can answer from, built once per Elasticsearch client."""

from elasticsearch import AsyncElasticsearch

from backend.config import Settings
from backend.domains.indexes import IndexName
from backend.repositories.kilt import ElasticsearchKiltRepository
from backend.repositories.musique import ElasticsearchMusiqueRepository
from backend.services.evidence import EvidenceService
from backend.services.kilt.kilt import KiltService
from backend.services.musique.musique import MusiqueService


def create_evidence_services(
    client: AsyncElasticsearch, settings: Settings
) -> dict[IndexName, EvidenceService]:
    return {
        IndexName.KILT: KiltService(
            ElasticsearchKiltRepository(client, settings.kilt_index)
        ),
        IndexName.MUSIQUE: MusiqueService(
            ElasticsearchMusiqueRepository(client, settings.musique_index)
        ),
    }
