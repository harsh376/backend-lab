"""Corpus-independent contract for retrieving answer evidence."""

from collections.abc import Sequence
from typing import Protocol

from backend.domains.kilt import ArticleEvidence


class EvidenceService(Protocol):
    """What the answer and eval workers need from a corpus."""

    @property
    def corpus_version(self) -> str: ...

    async def asearch_evidences(
        self, query: str, limit: int = 100
    ) -> list[ArticleEvidence]: ...

    async def agold_evidences(
        self, paragraphs: list[tuple[str, int]]
    ) -> list[ArticleEvidence]: ...


def group_gold_paragraphs(paragraphs: list[tuple[str, int]]) -> dict[str, set[int]]:
    """Group (article ID, paragraph ID) pairs by article in first-mention order."""
    if not paragraphs:
        raise ValueError("paragraphs must not be empty")
    wanted: dict[str, set[int]] = {}
    for article_id, paragraph_id in paragraphs:
        wanted.setdefault(article_id, set()).add(paragraph_id)
    return wanted


def gold_evidence(
    *,
    article_id: str,
    source_id: str,
    title: str,
    paragraphs: Sequence[str],
    keep: set[int],
    corpus_version: str,
) -> ArticleEvidence:
    """Offer synthesis only the paragraphs in keep.

    Paragraph IDs keep their positions, so citations resolve as usual. Other
    paragraphs are blanked so their text never leaves retrieval.
    """
    if max(keep) >= len(paragraphs) or min(keep) < 0:
        raise ValueError(f"paragraph out of range in {article_id}")
    return ArticleEvidence(
        article_id=article_id,
        corpus_version=corpus_version,
        wikipedia_id=source_id,
        title=title,
        paragraphs=[text if i in keep else "" for i, text in enumerate(paragraphs)],
        paragraph_ids=sorted(keep),
    )
