"""KILT repository contract and Elasticsearch persistence."""

from collections.abc import Iterable, Iterator
from typing import Protocol

from elasticsearch import AsyncElasticsearch

from backend.domains.articles import Article
from backend.domains.indexes import IndexName
from backend.domains.kilt import (
    KiltArticle,
    KiltSearchHit,
    extract_sections,
    split_categories,
)
from backend.repositories.elasticsearch_articles import (
    ArticleIndexSchema,
    ElasticsearchArticleRepository,
)
from backend.repositories.kilt_ranking import related_titles

INDEX_SETTINGS = {
    "number_of_shards": 1,
    "number_of_replicas": 0,
    "analysis": {
        # Markers are stripped only for searching; the stored paragraphs are left
        # untouched because anchor offsets point into them.
        "char_filter": {
            "kilt_markers": {
                "type": "pattern_replace",
                "pattern": r"^(?:Section::::|BULLET::::(?:-|\d+\.)?\s*)",
                "replacement": "",
            }
        },
        "analyzer": {
            "kilt_text": {
                "type": "custom",
                "char_filter": ["kilt_markers"],
                "tokenizer": "standard",
                "filter": ["lowercase"],
            }
        },
    },
}

# Only these fields are searchable; the rest of each record is kept in _source.
INDEX_MAPPINGS = {
    "dynamic": False,
    "properties": {
        "wikipedia_id": {"type": "keyword"},
        "wikipedia_title": {
            "type": "text",
            "fields": {"keyword": {"type": "keyword", "ignore_above": 256}},
        },
        "text": {"type": "text", "analyzer": "kilt_text"},
        "sections": {
            "type": "text",
            "fields": {"keyword": {"type": "keyword", "ignore_above": 256}},
        },
        "categories": {"type": "keyword"},
    },
}


KILT_SCHEMA = ArticleIndexSchema(
    id_field="wikipedia_id",
    title_field="wikipedia_title",
    paragraphs_field="text",
    settings=INDEX_SETTINGS,
    mappings=INDEX_MAPPINGS,
    extra_source=("anchors",),
)


class KiltRepository(Protocol):
    @property
    def corpus_version(self) -> str: ...

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]: ...

    async def asearch(self, query: str, limit: int = 10) -> list[KiltSearchHit]: ...

    async def aget_article(self, article_id: str) -> KiltArticle: ...


class ElasticsearchKiltRepository(KiltRepository):
    """KILT articles on the shared article repository, with anchor expansion."""

    def __init__(self, client: AsyncElasticsearch, index_name: str = IndexName.KILT):
        self._articles = ElasticsearchArticleRepository(
            client, index_name, KILT_SCHEMA, expand=related_titles
        )

    @property
    def corpus_version(self) -> str:
        return self._articles.corpus_version

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]:
        """Bulk index KILT records; a generator from parse_json can be passed in.

        Returns (indexed, skipped, failed). Re-running skips indexed records.
        """
        return await self._articles.aimport_documents(_prepare(documents), batch_size)

    async def asearch(self, query: str, limit: int = 10) -> list[KiltSearchHit]:
        return [
            KiltSearchHit(**_kilt_fields(hit), score=hit.score, snippets=hit.snippets)
            for hit in await self._articles.asearch(query, limit)
        ]

    async def aget_article(self, article_id: str) -> KiltArticle:
        return KiltArticle(
            **_kilt_fields(await self._articles.aget_article(article_id))
        )


def _kilt_fields(article: Article) -> dict:
    return {
        "id": article.id,
        "wikipedia_id": article.source_id,
        "title": article.title,
        "paragraphs": article.paragraphs,
    }


def _prepare(documents: Iterable[dict]) -> Iterator[dict]:
    for document in documents:
        prepared = dict(document)
        if isinstance(prepared.get("categories"), str):
            prepared["categories"] = split_categories(prepared["categories"])
        prepared["sections"] = extract_sections(prepared.get("text", []))
        yield prepared
