"""Test MuSiQue corpus grouping, case building and sampling without Elasticsearch."""

import importlib.util
import json
from pathlib import Path

import pytest

from apps.evals.datasets.dataset import load_cases
from apps.evals.models import EvalCase, Evidence
from backend.services.musique.corpus import Corpus, text_hash

spec = importlib.util.spec_from_file_location(
    "musique_main", Path(__file__).with_name("main.py")
)
musique = importlib.util.module_from_spec(spec)
spec.loader.exec_module(musique)


def paragraph(idx, title, text, supporting=False):
    return {
        "idx": idx,
        "title": title,
        "paragraph_text": text,
        "is_supporting": supporting,
    }


def record(record_id="2hop__1_2", question="Who leads the band of Joe?"):
    return {
        "id": record_id,
        "question": question,
        "answer": "Ann",
        "answer_aliases": ["Ann B.", "Ann"],
        "answerable": True,
        "paragraphs": [
            paragraph(0, "Band", "Ann leads  Band.", supporting=True),
            paragraph(1, "Joe", "Joe plays in Band.", supporting=True),
            paragraph(2, "Band", "Band formed in 1990."),
        ],
        "question_decomposition": [
            {"id": 1, "question": "Joe >> member of", "paragraph_support_idx": 1},
            {"id": 2, "question": "#1 >> leader", "paragraph_support_idx": 0},
        ],
    }


def test_case_orders_evidence_by_reasoning_step():
    corpus = Corpus()
    raw = record()
    for p in raw["paragraphs"]:
        corpus.add(p["title"], p["paragraph_text"])
    case = EvalCase.model_validate(musique.make_case(raw, corpus))
    assert [e.model_extra["title"] for e in case.evidence_sets[0]] == ["Joe", "Band"]
    assert case.evidence_sets[0][1].start_paragraph_id == 0
    assert case.accepted_answers == ["Ann", "Ann B."]
    assert {"multi-hop", "2-hop", "musique-2hop"} <= set(case.tags)


def test_sampling_is_seeded_and_stratified():
    records = [
        record(f"{hops}hop__{n}", f"question {hops} {n}")
        for hops in (2, 3, 4)
        for n in range(10)
    ]
    first, counts = musique.sample_records(records, per_hop=3, seed=7)
    again, _ = musique.sample_records(list(reversed(records)), per_hop=3, seed=7)
    assert [r["id"] for r in first] == [r["id"] for r in again]
    assert counts["4-hop"] == {"eligible": 10, "selected": 3}
    with pytest.raises(ValueError):
        musique.sample_records(records, per_hop=11, seed=7)


@pytest.mark.parametrize(
    "source,expected",
    [
        (None, ["article_missing"]),
        ({"paragraphs": ["Band"]}, ["paragraph_out_of_bounds"]),
        ({"paragraphs": ["Band", "Other text."]}, ["text_mismatch"]),
        ({"paragraphs": ["Band", "Ann leads Band."]}, []),
    ],
)
def test_inspect_evidence(source, expected):
    evidence = Evidence(
        wikipedia_id="msq-1",
        start_paragraph_id=1,
        end_paragraph_id=1,
        text_sha256=text_hash("Ann leads Band."),
    )
    assert musique.inspect_evidence(evidence, source) == expected


def test_bundled_dataset_is_valid_and_pinned_to_its_index():
    path = Path(__file__).with_name("dev.json")
    cases = load_cases(path)
    manifest = json.loads(path.with_name("manifest.json").read_text())
    assert len(cases) == manifest["case_counts"]["dev"]
    assert all("multi-hop" in case.tags for case in cases)
    assert manifest["corpus"] == "musique"
    assert all(case.corpus == "musique" for case in cases)
