"""Corpus-neutral articles stored as ordered paragraphs in a search index."""

from backend.domains.base import DomainModel


class Article(DomainModel):
    """An indexed article.

    id is the search index document ID; source_id is the corpus's own article
    identifier (a Wikipedia ID for KILT), which evaluation evidence refers to.
    """

    id: str
    source_id: str
    title: str
    paragraphs: tuple[str, ...]


class ArticleSearchHit(Article):
    score: float | None
    snippets: tuple[str, ...] = ()
