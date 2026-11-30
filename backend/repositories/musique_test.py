from unittest.mock import AsyncMock

from backend.repositories.musique import ElasticsearchMusiqueRepository


async def test_search_uses_musique_fields_without_link_expansion():
    client = AsyncMock()
    client.search.return_value = {
        "hits": {
            "hits": [
                {
                    "_id": "msq-1",
                    "_source": {
                        "article_id": "msq-1",
                        "title": "Band",
                        "paragraphs": ["Ann leads the band."],
                    },
                    "highlight": {"paragraphs": ["Ann <em>leads</em>"]},
                },
                {
                    "_id": "msq-2",
                    "_source": {"title": "Joe", "paragraphs": ["Joe plays."]},
                },
            ]
        }
    }
    hits = await ElasticsearchMusiqueRepository(client).asearch("who leads band", 5)
    assert [h.source_id for h in hits] == ["msq-1", "msq-2"]
    assert hits[0].paragraphs == ("Ann leads the band.",)
    assert hits[0].snippets == ("Ann <em>leads</em>",)
    kwargs = client.search.call_args.kwargs
    assert kwargs["index"] == "musique"
    assert kwargs["source"] == ["title", "article_id", "paragraphs"]
    assert kwargs["query"]["multi_match"]["fields"] == ["title^3", "paragraphs"]
    # No anchors, so only the first-pass query runs.
    client.search.assert_awaited_once()


async def test_import_creates_musique_index_and_strips_document_ids(monkeypatch):
    client = AsyncMock()
    client.indices.exists.return_value = False
    seen = []

    async def streaming_bulk(es, actions, **kwargs):
        for action in actions:
            seen.append(action)
            yield True, {"create": {"status": 201}}

    monkeypatch.setattr(
        "backend.repositories.elasticsearch_articles.helpers.async_streaming_bulk",
        streaming_bulk,
    )
    document = {"_id": "msq-1", "article_id": "msq-1", "title": "T", "paragraphs": []}
    repository = ElasticsearchMusiqueRepository(client, "musique-test")
    assert await repository.aimport_documents([document]) == (1, 0, 0)
    mappings = client.indices.create.call_args.kwargs["mappings"]
    assert set(mappings["properties"]) == {"article_id", "title", "paragraphs"}
    assert seen[0]["_index"] == "musique-test"
    assert "_id" not in seen[0]["_source"]
