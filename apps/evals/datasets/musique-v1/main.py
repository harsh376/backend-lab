"""Build the MuSiQue corpus index and the MuSiQue v1 evaluation dataset.

The corpus builder and index live in backend/services/musique and
backend/repositories/musique; this script drives them and samples dev cases.
"""

import argparse
import asyncio
import hashlib
import json
import random
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from elastic_transport import TransportError
from elasticsearch import ApiError, AsyncElasticsearch, NotFoundError

# Support direct execution by file path from an uninstalled checkout.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from apps.evals.datasets.dataset import load_cases, question_group_id  # noqa: E402
from apps.evals.models import EvalCase, Evidence, VerificationTag  # noqa: E402
from backend.domains.indexes import IndexName  # noqa: E402
from backend.repositories.musique import (  # noqa: E402
    MUSIQUE_SCHEMA,
    ElasticsearchMusiqueRepository,
)
from backend.services.musique.corpus import (  # noqa: E402
    Corpus,
    build_corpus,
    read_jsonl,
    text_hash,
)
from backend.services.musique.musique import MusiqueService  # noqa: E402

DATASET_DIR = Path(__file__).parent
DEFAULT_INDEX = IndexName.MUSIQUE
HOP_COUNTS = (2, 3, 4)
VERIFICATION_TAGS = {tag.value for tag in VerificationTag}
SOURCE = {
    "dataset": "MuSiQue v1.0",
    "url": "https://github.com/StonyBrookNLP/musique",
    "license": "CC BY 4.0",
    "archive": (
        "musique_v1.0.zip (Google Drive file 1tGdADlNjWFaHLeZZGShh2IRcpO6Lv24h)"
    ),
    "citation": (
        "Trivedi, Balasubramanian, Khot, Sabharwal. 2022. MuSiQue: Multihop "
        "Questions via Single-hop Question Composition. TACL 10:539-554. "
        "doi:10.1162/tacl_a_00475"
    ),
    "corpus_construction": (
        "IRCoT open-domain corpus (Trivedi et al., ACL 2023, Appendix A, "
        "doi:10.18653/v1/2023.acl-long.557): all paragraphs of musique_ans and "
        "musique_full train/dev/test questions; 139,408 unique paragraphs here "
        "vs 139,416 reported by IRCoT."
    ),
}


def hop_count(record: dict) -> int:
    match = re.match(r"(\d)hop", record["id"])
    if not match:
        raise ValueError(f"unrecognized MuSiQue id: {record['id']}")
    return int(match.group(1))


def make_case(record: dict, corpus: Corpus, split: str = "dev") -> dict:
    paragraphs = record["paragraphs"]
    decomposition = record["question_decomposition"]
    # Order evidence by reasoning step; fall back to supporting flags.
    indices = [step["paragraph_support_idx"] for step in decomposition]
    indices += [
        p["idx"] for p in paragraphs if p["is_supporting"] and p["idx"] not in indices
    ]
    evidence, seen = [], set()
    for index in indices:
        if index is None:
            continue
        paragraph = paragraphs[index]
        doc_id, paragraph_id = corpus.locate(
            paragraph["title"], paragraph["paragraph_text"]
        )
        if (doc_id, paragraph_id) in seen:
            continue
        seen.add((doc_id, paragraph_id))
        evidence.append(
            {
                "wikipedia_id": doc_id,
                "start_paragraph_id": paragraph_id,
                "end_paragraph_id": paragraph_id,
                "title": paragraph["title"],
                "text_sha256": text_hash(paragraph["paragraph_text"]),
            }
        )
    hops = hop_count(record)
    answers = list(
        dict.fromkeys(
            a.strip()
            for a in [record["answer"], *record.get("answer_aliases", [])]
            if a.strip()
        )
    )
    case = {
        "case_id": f"musique-{split}-{record['id']}",
        "group_id": question_group_id(record["question"]),
        "question": record["question"],
        "source": {
            "dataset": "musique",
            "split": split,
            "record_id": record["id"],
            "filename": split_file(split),
            "original_output": {
                "answer": record["answer"],
                "answer_aliases": record.get("answer_aliases", []),
                "question_decomposition": decomposition,
            },
        },
        "accepted_answers": answers,
        "answerable": True,
        "corpus": IndexName.MUSIQUE,
        "evidence_sets": [evidence],
        "tags": [
            "multi-hop",
            f"{hops}-hop",
            "musique-" + record["id"].split("__", 1)[0],
        ],
    }
    EvalCase.model_validate(case)
    return case


def sample_records(
    records: list[dict], per_hop: int, seed: int
) -> tuple[list[dict], dict]:
    """Shuffle each hop stratum with one seeded RNG; keep unique questions."""
    rng = random.Random(seed)
    strata: dict[int, list[dict]] = {}
    for record in records:
        if record.get("answerable", True):
            strata.setdefault(hop_count(record), []).append(record)
    selected, counts, seen = [], {}, set()
    for hops in HOP_COUNTS:
        stratum = sorted(strata.get(hops, []), key=lambda r: r["id"])
        rng.shuffle(stratum)
        taken = 0
        for record in stratum:
            if taken == per_hop:
                break
            group = question_group_id(record["question"])
            if group in seen:
                continue
            seen.add(group)
            selected.append(record)
            taken += 1
        if taken < per_hop:
            raise ValueError(f"only {taken} eligible {hops}-hop records")
        counts[f"{hops}-hop"] = {"eligible": len(stratum), "selected": taken}
    return selected, counts


def split_file(split: str) -> str:
    return f"musique_ans_v1.0_{split}.jsonl"


def build_dataset(args) -> Path:
    split = args.split
    output_dir = Path(args.output_dir or DATASET_DIR.with_name(dataset_name(split)))
    cases_path = output_dir / f"{split}.json"
    if cases_path.exists() and not args.overwrite:
        raise FileExistsError(f"{cases_path} exists; pass --overwrite")
    data_dir = Path(args.data_dir).expanduser()
    corpus = build_corpus(data_dir)
    records = list(read_jsonl(data_dir / split_file(split)))
    selected, counts = sample_records(records, args.per_hop, args.seed)
    cases = [make_case(record, corpus, split) for record in selected]
    output_dir.mkdir(parents=True, exist_ok=True)
    cases_path.write_text(json.dumps(cases, indent=2, ensure_ascii=False) + "\n")
    source = next(s for s in corpus.sources if s["filename"] == split_file(split))
    manifest = {
        "dataset_version": dataset_name(split),
        "schema_version": 1,
        "corpus": IndexName.MUSIQUE,
        "corpus_index": args.index,
        "source": SOURCE,
        "corpus_snapshot": corpus.snapshot(),
        "files": {split: cases_path.name},
        "case_counts": {split: len(cases)},
        "status": f"{split}_unreviewed",
        "split_seed": args.seed,
        "split_group_key": "group_id",
        "sampling": {
            "seed": args.seed,
            "method": (
                "one random.Random(seed); for hop counts 2, 3, 4 in order, sort "
                f"answerable {split} records by id, shuffle, and take the first "
                "per_hop unique normalized questions"
            ),
            "per_hop": args.per_hop,
            "source": {
                "dataset": "musique",
                "split": split,
                "filename": split_file(split),
                "sha256": source["sha256"],
                "source_record_count": len(records),
            },
            "strata": counts,
        },
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return cases_path


def dataset_name(split: str) -> str:
    """The dev sample is the eval set; other splits get their own directory."""
    return "musique-v1" if split == "dev" else f"musique-v1-{split}"


async def index_corpus(args) -> int:
    corpus = build_corpus(Path(args.data_dir).expanduser(), hash_files=False)
    print(
        f"{len(corpus.locations)} unique paragraphs in "
        f"{len(corpus.articles)} articles from "
        f"{sum(s['paragraphs'] for s in corpus.sources)} occurrences"
    )
    async with AsyncElasticsearch(args.elasticsearch_url) as client:
        service = MusiqueService(ElasticsearchMusiqueRepository(client, args.index))
        indexed, skipped, failed = await service.aimport_documents(
            corpus.documents(), batch_size=args.batch_size
        )
        await client.indices.refresh(index=args.index)
        count = (await client.count(index=args.index))["count"]
    print(
        f"indexed={indexed} skipped={skipped} failed={failed} "
        f"index={args.index} documents={count}"
    )
    return 0 if not failed and count == len(corpus.articles) else 1


def inspect_evidence(evidence: Evidence, source: dict | None) -> list[str]:
    if source is None:
        return ["article_missing"]
    paragraphs = source.get(MUSIQUE_SCHEMA.paragraphs_field, [])
    if evidence.end_paragraph_id >= len(paragraphs):
        return ["paragraph_out_of_bounds"]
    expected = (evidence.model_extra or {}).get("text_sha256")
    if expected and text_hash(paragraphs[evidence.start_paragraph_id]) != expected:
        return ["text_mismatch"]
    return []


async def verify_cases(
    cases: list[EvalCase], client: AsyncElasticsearch, index: str
) -> list[dict]:
    results = []
    for case in cases:
        checks = []
        for evidence_set in case.evidence_sets:
            for evidence in evidence_set:
                try:
                    response = await client.get(index=index, id=evidence.wikipedia_id)
                    source = response["_source"]
                except NotFoundError:
                    source = None
                checks.append(
                    {
                        "wikipedia_id": evidence.wikipedia_id,
                        "paragraph_id": evidence.start_paragraph_id,
                        "errors": inspect_evidence(evidence, source),
                    }
                )
        page_ok = all("article_missing" not in c["errors"] for c in checks)
        passage_ok = not any(c["errors"] for c in checks)
        results.append(
            {
                "case_id": case.case_id,
                "page_verified": bool(checks) and page_ok,
                "passage_verified": bool(checks) and passage_ok,
                "checks": checks,
            }
        )
    return results


def apply_verification(path: Path, results: list[dict]) -> None:
    records = json.loads(path.read_text(encoding="utf-8"))
    by_id = {r["case_id"]: r for r in results}
    for record in records:
        result = by_id[record["case_id"]]
        tags = [t for t in record["tags"] if t not in VERIFICATION_TAGS]
        tags += [tag.value for tag in VerificationTag if result[tag.value]]
        record["tags"] = tags
    path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")


async def verify_dataset(args) -> int:
    path = Path(args.dataset)
    cases = load_cases(path)
    async with AsyncElasticsearch(args.elasticsearch_url) as client:
        results = await verify_cases(cases, client, args.index)
    counts = Counter()
    for result in results:
        counts["page_verified"] += result["page_verified"]
        counts["passage_verified"] += result["passage_verified"]
    report = {
        "dataset": str(path),
        "dataset_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "index": args.index,
        "cases": len(results),
        **counts,
        "results": results,
    }
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n")
    if args.write:
        apply_verification(path, results)
    print(
        f"{counts['page_verified']}/{len(results)} page_verified, "
        f"{counts['passage_verified']}/{len(results)} passage_verified"
    )
    return 0 if counts["passage_verified"] == len(results) else 1


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def elasticsearch(command):
        command.add_argument("--elasticsearch-url", default="http://localhost:9200")
        command.add_argument("--index", default=DEFAULT_INDEX)

    index = commands.add_parser("index", help="Index deduplicated paragraphs")
    index.add_argument("--data-dir", required=True)
    index.add_argument("--batch-size", type=int, default=500)
    elasticsearch(index)

    build = commands.add_parser("build", help="Sample dev.json and manifest.json")
    build.add_argument("--data-dir", required=True)
    build.add_argument("--per-hop", type=int, default=20)
    build.add_argument("--seed", type=int, default=42)
    build.add_argument(
        "--split",
        choices=["dev", "train"],
        default="dev",
        help="train samples a tuning set into musique-v1-train",
    )
    build.add_argument("--output-dir", help="default: the split's dataset directory")
    build.add_argument("--overwrite", action="store_true")
    build.add_argument("--verify", action="store_true")
    elasticsearch(build)

    verify = commands.add_parser("verify", help="Check evidence against the index")
    verify.add_argument("--dataset", default=str(DATASET_DIR / "dev.json"))
    verify.add_argument("--write", action="store_true")
    verify.add_argument(
        "--report",
        default=str(DATASET_DIR.parents[1] / "runs/musique-v1-verification.json"),
    )
    elasticsearch(verify)
    return parser


def main() -> None:
    args = make_parser().parse_args()
    try:
        if args.command == "index":
            sys.exit(asyncio.run(index_corpus(args)))
        if args.command == "build":
            path = build_dataset(args)
            print(f"wrote {path}")
            if args.verify:
                args.dataset, args.write = str(path), True
                args.report = str(
                    DATASET_DIR.parents[1]
                    / f"runs/{dataset_name(args.split)}-verification.json"
                )
                sys.exit(asyncio.run(verify_dataset(args)))
            return
        sys.exit(asyncio.run(verify_dataset(args)))
    except (OSError, ValueError, ApiError, TransportError) as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
