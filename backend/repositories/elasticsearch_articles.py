"""Elasticsearch persistence and retrieval for paragraph-structured articles.

Each corpus (KILT, MuSiQue) supplies an ArticleIndexSchema naming its fields
and index configuration; ranking is shared so retrieval behaves the same way
across corpora.
"""

import asyncio
import logging
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from elasticsearch import AsyncElasticsearch, helpers

from backend.domains.articles import Article, ArticleSearchHit
from backend.repositories.article_ranking import (
    CANDIDATE_LIMIT,
    fuse_rankings,
    page_id,
    rank_passages,
)

logger = logging.getLogger(__name__)
HTTP_CONFLICT = 409

# Given the query and the first-pass hits, return titles to fetch as extra
# candidates (for example, articles linked from the best seed paragraphs).
type Expansion = Callable[[str, list[dict]], list[str]]


@dataclass(frozen=True)
class ArticleIndexSchema:
    id_field: str
    title_field: str
    paragraphs_field: str
    settings: dict
    mappings: dict
    # Extra stored fields that expansion needs from each hit.
    extra_source: tuple[str, ...] = field(default=())

    @property
    def title_keyword(self) -> str:
        return f"{self.title_field}.keyword"


class ElasticsearchArticleRepository:
    def __init__(
        self,
        client: AsyncElasticsearch,
        index_name: str,
        schema: ArticleIndexSchema,
        expand: Expansion | None = None,
    ):
        self._client = client
        self._index_name = index_name
        self._schema = schema
        self._expand = expand

    @property
    def corpus_version(self) -> str:
        return self._index_name

    async def aimport_documents(
        self, documents: Iterable[dict], batch_size: int = 500
    ) -> tuple[int, int, int]:
        """Bulk create documents keyed by their _id; returns (indexed, skipped, failed).

        Documents are consumed lazily. They are only ever created, so re-running
        an import skips the ones already indexed.
        """
        await self._acreate_index_if_missing()
        indexed = skipped = failed = 0
        results = helpers.async_streaming_bulk(
            self._client,
            self._actions(documents),
            chunk_size=batch_size,
            max_retries=3,
            raise_on_error=False,
        )
        async for ok, item in results:
            if ok:
                indexed += 1
            elif item["create"]["status"] == HTTP_CONFLICT:
                skipped += 1
            else:
                failed += 1
                logger.warning("Failed to index document: %s", item)
        return indexed, skipped, failed

    async def asearch(self, query: str, limit: int = 10) -> list[ArticleSearchHit]:
        schema = self._schema
        search_options = {
            "index": self._index_name,
            "highlight": {
                "fields": {
                    schema.paragraphs_field: {
                        "number_of_fragments": 3,
                        "fragment_size": 200,
                    }
                },
                # Elasticsearch refuses to highlight text longer than 1,000,000
                # characters, so truncate very long articles instead of failing.
                "max_analyzed_offset": 999_999,
            },
            "source": [
                schema.title_field,
                schema.id_field,
                schema.paragraphs_field,
                *schema.extra_source,
            ],
            # Candidate generation is independent of the requested output size.
            "size": max(CANDIDATE_LIMIT, limit),
        }
        match = {
            "query": query,
            "fields": [f"{schema.title_field}^3", schema.paragraphs_field],
        }
        article_query = {
            "multi_match": {
                **match,
                # Blend term statistics across title and body. Their index
                # analyzers differ, so an explicit shared analyzer is needed.
                # Drop common words without stemming the indexed terms.
                "type": "cross_fields",
                "analyzer": "stop",
            }
        }
        response = await self._client.search(query=article_query, **search_options)
        if not response["hits"]["hits"]:
            # "To Be or Not to Be" contains only stop words. Retry with the
            # original field analyzers rather than returning no candidates.
            response = await self._client.search(
                query={"multi_match": match}, **search_options
            )
        hits = response["hits"]["hits"]
        linked_hits = []
        titles = (
            await asyncio.to_thread(self._expand, query, hits) if self._expand else []
        )
        if titles:
            linked_response = await self._client.search(
                query={
                    "bool": {
                        "must": [article_query],
                        "filter": [{"terms": {schema.title_keyword: titles}}],
                    }
                },
                **search_options,
            )
            linked_hits = linked_response["hits"]["hits"]
        candidates = {page_id(hit, schema.id_field): hit for hit in hits + linked_hits}
        passage_ranking = await asyncio.to_thread(
            rank_passages,
            query,
            list(candidates.values()),
            title_field=schema.title_field,
            paragraphs_field=schema.paragraphs_field,
            id_field=schema.id_field,
        )
        rankings = [
            [page_id(hit, schema.id_field) for hit in hits],
            [page_id(hit, schema.id_field) for hit in linked_hits],
            passage_ranking,
        ]
        results = []
        for source_id, score in fuse_rankings(rankings)[:limit]:
            hit = candidates[source_id]
            source = hit["_source"]
            results.append(
                ArticleSearchHit(
                    id=hit["_id"],
                    source_id=source_id,
                    title=source[schema.title_field],
                    paragraphs=tuple(source.get(schema.paragraphs_field, [])),
                    score=score,
                    snippets=tuple(
                        hit.get("highlight", {}).get(schema.paragraphs_field, [])
                    ),
                )
            )
        return results

    async def aget_article(self, article_id: str) -> Article:
        schema = self._schema
        response = await self._client.get(index=self._index_name, id=article_id)
        source = response["_source"]
        return Article(
            id=article_id,
            source_id=str(source.get(schema.id_field, article_id)),
            title=source[schema.title_field],
            paragraphs=tuple(source.get(schema.paragraphs_field, [])),
        )

    async def _acreate_index_if_missing(self) -> None:
        if await self._client.indices.exists(index=self._index_name):
            return
        await self._client.indices.create(
            index=self._index_name,
            settings=self._schema.settings,
            mappings=self._schema.mappings,
        )

    def _actions(self, documents: Iterable[dict]) -> Iterator[dict]:
        for document in documents:
            # _id is a metadata field and is rejected inside the document body.
            source = {key: value for key, value in document.items() if key != "_id"}
            yield {
                "_op_type": "create",
                "_index": self._index_name,
                "_id": document["_id"],
                "_source": source,
            }
