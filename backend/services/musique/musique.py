"""MuSiQue corpus import and evidence retrieval."""

from collections.abc import Iterable

from backend.domains.kilt import ArticleEvidence
from backend.repositories.musique import MusiqueRepository
from backend.services.evidence import (
    EvidenceService,
    gold_evidence,
    group_gold_paragraphs,
)


class MusiqueService(EvidenceService):
    def __init__(self, repository: MusiqueRepository):
        self._repository = repository

    @property
    def corpus_version(self) -> str:
        return self._repository.corpus_version

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]:
        return await self._repository.aimport_documents(documents, batch_size)

    async def asearch_evidences(
        self, query: str, limit: int = 100
    ) -> list[ArticleEvidence]:
        """Return one complete evidence per article in search rank order."""
        if not query.strip():
            raise ValueError("query must not be empty")
        if limit < 1:
            raise ValueError("limit must be at least 1")
        return [
            ArticleEvidence(
                article_id=article.id,
                corpus_version=self._repository.corpus_version,
                wikipedia_id=article.source_id,
                title=article.title,
                paragraphs=list(article.paragraphs),
            )
            for article in await self._repository.asearch(query, limit)
        ]

    async def agold_evidences(
        self, paragraphs: list[tuple[str, int]]
    ) -> list[ArticleEvidence]:
        """Return the given articles with every other paragraph blanked."""
        evidences = []
        for article_id, keep in group_gold_paragraphs(paragraphs).items():
            article = await self._repository.aget_article(article_id)
            evidences.append(
                gold_evidence(
                    article_id=article.id,
                    source_id=article.source_id,
                    title=article.title,
                    paragraphs=article.paragraphs,
                    keep=keep,
                    corpus_version=self._repository.corpus_version,
                )
            )
        return evidences
