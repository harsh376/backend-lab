# MuSiQue v1 dataset

Run commands from the repository root. MuSiQue questions are multi-hop by
construction: each later hop needs an entity found in an earlier one, so the
dataset tests sequential retrieval rather than comparison.

The bundled `dev.json` has 60 answerable dev cases, 20 each of 2, 3 and 4 hops,
sampled with seed 42. `manifest.json` records the sampling, source hashes and
the corpus snapshot. All 60 cases are `page_verified` and `passage_verified`
against the `musique` index. Gold answers have not been reviewed yet
(`status: dev_unreviewed`).

## Source data

Download `musique_v1.0.zip` (272 MB) from the
[MuSiQue repository](https://github.com/StonyBrookNLP/musique) and unzip it:

```sh
mkdir -p ~/Desktop/musique && cd ~/Desktop/musique
uvx gdown 1tGdADlNjWFaHLeZZGShh2IRcpO6Lv24h -O musique_v1.0.zip
unzip musique_v1.0.zip
```

Cases are sampled from `musique_ans_v1.0_dev.jsonl`; the corpus uses all six files.

## Corpus index

MuSiQue is not part of KILT and its paragraphs come from a different Wikipedia
snapshot, so it has its own Elasticsearch index, repository and service:

- `backend/services/musique/corpus.py` builds the corpus with IRCoT's
  open-domain construction (Trivedi et al., 2023, Appendix A): all supporting
  and non-supporting paragraphs of every train, dev and test question in both
  releases, `musique_ans` (answerable) and `musique_full` (which adds an
  unanswerable twin of each question, with look-alike paragraphs in place of
  the supporting ones). Paragraphs are deduplicated on title plus
  whitespace-normalized text and grouped into one article per title, in
  first-seen order. The `musique_ans` files are read first, so the full files
  only append paragraphs and never move the IDs of answerable ones.
- `backend/repositories/musique.py` (`ElasticsearchMusiqueRepository`) stores
  documents as `{article_id, title, paragraphs}`. Paragraph IDs are zero-based
  positions. `article_id` is `msq-` plus the first 16 hex digits of
  `sha256(title)`. There are no anchors, so no link expansion.
- `backend/services/musique/musique.py` (`MusiqueService`) returns search and
  gold evidence in the same `ArticleEvidence` shape as `KiltService`.

Both repositories wrap `ElasticsearchArticleRepository`
(`backend/repositories/elasticsearch_articles.py`), which owns the shared
search pipeline (cross-field BM25, local passage ranking, rank fusion), bulk
import and article lookup.

```sh
uv run python apps/evals/datasets/musique-v1/main.py index \
  --data-dir ~/Desktop/musique/data
```

This creates the `musique` index (override with `--index`; workers read
`MUSIQUE_INDEX`): 1,488,543 paragraph occurrences become 139,408 unique
paragraphs in 114,719 articles (IRCoT reports 139,416). Indexing only creates documents, so a rerun
skips existing ones; delete the index first if the corpus changes.

## Build

```sh
uv run python apps/evals/datasets/musique-v1/main.py build \
  --data-dir ~/Desktop/musique/data --per-hop 20 --seed 42 --overwrite --verify
```

One `random.Random(seed)` shuffles each hop stratum (sorted by ID) in order 2,
3, 4, and the first `--per-hop` unique normalized questions are kept. Each case
has one evidence set: the supporting paragraphs in reasoning-step order (from
`question_decomposition`), each a single-paragraph range carrying its `title`
and a `text_sha256` of the normalized paragraph. `accepted_answers` is the
answer plus its aliases. Tags: `multi-hop`, `2-hop`/`3-hop`/`4-hop`, and the
MuSiQue composition type (for example `musique-3hop1`).

## Verify

```sh
uv run python apps/evals/datasets/musique-v1/main.py verify --write
```

Checks that every evidence article exists in the index and that the referenced
paragraph's hash matches. Report: `apps/evals/runs/musique-v1-verification.json`.

## Run evals

Each case records `corpus: musique`. Workers hold services for both corpora and
pick one per case (`AnswerRequest.corpus`), so no restart is needed, and cases
exported to a hosted dataset are still answered from this index. Pass `dataset: "musique-v1"` to `run_evals` or
`run_retrieval_evals`, for example `{"dataset": "musique-v1", "limit": null}`.
Add `strategy: "oracle"` to `run_evals` to answer from the gold paragraphs only.

## Citation and license

MuSiQue is distributed under the
[CC BY 4.0 license](https://creativecommons.org/licenses/by/4.0/) by its authors
([StonyBrookNLP/musique](https://github.com/StonyBrookNLP/musique)). The
paragraphs, questions and answers in `dev.json` and in the `musique` index are
taken from MuSiQue v1.0; the sampling, grouping and evidence mapping here are
our changes.

> Harsh Trivedi, Niranjan Balasubramanian, Tushar Khot, and Ashish Sabharwal.
> 2022. MuSiQue: Multihop Questions via Single-hop Question Composition.
> *Transactions of the Association for Computational Linguistics*, 10:539–554.
> https://doi.org/10.1162/tacl_a_00475

```bibtex
@article{trivedi-etal-2022-musique,
  title     = {{M}u{S}i{Q}ue: Multihop Questions via Single-hop Question Composition},
  author    = {Trivedi, Harsh and Balasubramanian, Niranjan and Khot, Tushar and Sabharwal, Ashish},
  journal   = {Transactions of the Association for Computational Linguistics},
  volume    = {10},
  pages     = {539--554},
  year      = {2022},
  publisher = {MIT Press},
  doi       = {10.1162/tacl_a_00475},
  url       = {https://aclanthology.org/2022.tacl-1.31/}
}
```

The open-domain corpus construction follows:

> Harsh Trivedi, Niranjan Balasubramanian, Tushar Khot, and Ashish Sabharwal.
> 2023. Interleaving Retrieval with Chain-of-Thought Reasoning for
> Knowledge-Intensive Multi-Step Questions. In *Proceedings of the 61st Annual
> Meeting of the Association for Computational Linguistics (Volume 1: Long
> Papers)*, pages 10014–10037. https://doi.org/10.18653/v1/2023.acl-long.557
