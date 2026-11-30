import json
from unittest.mock import AsyncMock

import pytest

from backend.domains.articles import Article, ArticleSearchHit
from backend.services.musique.corpus import (
    CORPUS_FILES,
    Corpus,
    build_corpus,
    document_id,
)
from backend.services.musique.musique import MusiqueService


def test_corpus_dedupes_whitespace_and_groups_by_title():
    corpus = Corpus()
    band = document_id("Band")
    assert corpus.add("Band", "Ann leads Band.") == (band, 0)
    assert corpus.add("Band", "Ann  leads\nBand.") == (band, 0)
    assert corpus.add("Band", "Band formed in 1990.") == (band, 1)
    assert corpus.add("Joe", "Ann leads Band.") == (document_id("Joe"), 0)
    documents = {d["title"]: d for d in corpus.documents()}
    assert documents["Band"] == {
        "_id": band,
        "article_id": band,
        "title": "Band",
        "paragraphs": ["Ann leads Band.", "Band formed in 1990."],
    }


def test_build_corpus_reads_every_split_in_order(tmp_path):
    for number, filename in enumerate(CORPUS_FILES):
        record = {
            "paragraphs": [
                {"title": "Shared", "paragraph_text": "Same text."},
                {"title": "Shared", "paragraph_text": f"Split {number}."},
            ]
        }
        (tmp_path / filename).write_text(json.dumps(record) + "\n")
    corpus = build_corpus(tmp_path)
    splits = [f"Split {n}." for n in range(len(CORPUS_FILES))]
    assert CORPUS_FILES[0].startswith("musique_ans")
    assert corpus.articles["Shared"] == ["Same text.", *splits]
    snapshot = corpus.snapshot()
    assert snapshot["paragraph_occurrences"] == 2 * len(CORPUS_FILES)
    assert snapshot["unique_paragraphs"] == len(CORPUS_FILES) + 1
    assert all(source["sha256"] for source in snapshot["source_files"])


async def test_service_maps_search_hits_and_gold_paragraphs():
    repository = AsyncMock()
    repository.corpus_version = "musique"
    repository.asearch.return_value = [
        ArticleSearchHit(
            id="msq-1", source_id="msq-1", title="Band", paragraphs=("a", "b"), score=1
        )
    ]
    repository.aget_article.return_value = Article(
        id="msq-1", source_id="msq-1", title="Band", paragraphs=("a", "b", "c")
    )
    service = MusiqueService(repository)
    (evidence,) = await service.asearch_evidences("band", 10)
    assert (evidence.wikipedia_id, evidence.corpus_version) == ("msq-1", "musique")
    (gold,) = await service.agold_evidences([("msq-1", 2), ("msq-1", 0)])
    assert gold.paragraphs == ["a", "", "c"]
    with pytest.raises(ValueError):
        await service.asearch_evidences(" ", 10)


@pytest.mark.parametrize("keep", [{1}, {1, 3}])
async def test_gold_evidence_offers_synthesis_only_gold_paragraphs(keep):
    from unittest.mock import Mock

    from temporalio.converter import DataConverter

    from backend.domains.kilt import ArticleEvidence
    from backend.services.answer_synthesis.answer_synthesis import (
        ExtractiveSynthesisService,
        FullArticleSynthesisService,
        SynthesisInput,
    )
    from backend.services.evidence import gold_evidence

    evidence = gold_evidence(
        article_id="a",
        source_id="a",
        title="T",
        paragraphs=["distractor", "Gold answer", "noise", "More gold"],
        keep=keep,
        corpus_version="musique",
    )
    # The selection survives the Temporal boundary between the two activities.
    converter = DataConverter.default
    (evidence,) = await converter.decode(
        await converter.encode([evidence]), [ArticleEvidence]
    )
    data = SynthesisInput("q", evidences=[evidence])
    assert [p.paragraph_id for p in data.citation_paragraphs()] == sorted(keep)

    # The first gold paragraph is not the article's first paragraph.
    result = await ExtractiveSynthesisService().synthesize(data)
    assert not result.abstained
    assert result.short_answer == "Gold answer"
    assert result.citations[0].paragraph_ref == "musique:a:1"

    messages = FullArticleSynthesisService(model=Mock())._serialize_messages(data)
    (article,) = json.loads(messages[1]["content"])["articles"]
    assert [p["paragraph_id"] for p in article["paragraphs"]] == sorted(keep)
    assert all(p["text"] for p in article["paragraphs"])
