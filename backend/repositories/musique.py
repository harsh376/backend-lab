"""MuSiQue paragraphs in their own Elasticsearch index."""

from collections.abc import Iterable
from typing import Protocol

from elasticsearch import AsyncElasticsearch

from backend.domains.articles import Article, ArticleSearchHit
from backend.domains.indexes import IndexName
from backend.repositories.elasticsearch_articles import (
    ArticleIndexSchema,
    ElasticsearchArticleRepository,
)

INDEX_SETTINGS = {
    "number_of_shards": 1,
    "number_of_replicas": 0,
    "analysis": {
        "analyzer": {
            "musique_text": {
                "type": "custom",
                "tokenizer": "standard",
                "filter": ["lowercase"],
            }
        }
    },
}

INDEX_MAPPINGS = {
    "dynamic": False,
    "properties": {
        "article_id": {"type": "keyword"},
        "title": {
            "type": "text",
            "fields": {"keyword": {"type": "keyword", "ignore_above": 256}},
        },
        "paragraphs": {"type": "text", "analyzer": "musique_text"},
    },
}

MUSIQUE_SCHEMA = ArticleIndexSchema(
    id_field="article_id",
    title_field="title",
    paragraphs_field="paragraphs",
    settings=INDEX_SETTINGS,
    mappings=INDEX_MAPPINGS,
)


class MusiqueRepository(Protocol):
    @property
    def corpus_version(self) -> str: ...

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]: ...

    async def asearch(self, query: str, limit: int = 10) -> list[ArticleSearchHit]: ...

    async def aget_article(self, article_id: str) -> Article: ...


class ElasticsearchMusiqueRepository(MusiqueRepository):
    """MuSiQue articles on the shared article repository.

    There are no anchors, so no link expansion.
    """

    def __init__(self, client: AsyncElasticsearch, index_name: str = IndexName.MUSIQUE):
        self._articles = ElasticsearchArticleRepository(
            client, index_name, MUSIQUE_SCHEMA
        )

    @property
    def corpus_version(self) -> str:
        return self._articles.corpus_version

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]:
        return await self._articles.aimport_documents(documents, batch_size)

    async def asearch(self, query: str, limit: int = 10) -> list[ArticleSearchHit]:
        return await self._articles.asearch(query, limit)

    async def aget_article(self, article_id: str) -> Article:
        return await self._articles.aget_article(article_id)
