"""Build the MuSiQue retrieval corpus from the released question files.

MuSiQue ships each question with ~20 Wikipedia paragraphs (supporting plus
distractors). Following the open-domain construction of Trivedi et al.
(2023, IRCoT, Appendix A), the corpus combines every question's paragraphs in
the train, dev and test splits of both releases: musique_ans (answerable) and
musique_full (which adds an unanswerable twin per question, with look-alike
paragraphs in place of supporting ones). Paragraphs are deduplicated and
grouped into one article per title. IRCoT reports 139,416 paragraphs; this
normalization gives 139,408.

The musique_ans files are read first, so adding the full files appends new
paragraphs without moving existing paragraph IDs.
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

DEV_FILE = "musique_ans_v1.0_dev.jsonl"
CORPUS_FILES = (
    "musique_ans_v1.0_train.jsonl",
    DEV_FILE,
    "musique_ans_v1.0_test.jsonl",
    "musique_full_v1.0_train.jsonl",
    "musique_full_v1.0_dev.jsonl",
    "musique_full_v1.0_test.jsonl",
)


def normalize(text: str) -> str:
    return " ".join(text.split())


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def document_id(title: str) -> str:
    return "msq-" + hashlib.sha256(title.encode()).hexdigest()[:16]


def read_jsonl(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError as error:
                raise ValueError(f"{path}:{number}: {error}") from error
            if not isinstance(record, dict):
                raise ValueError(f"{path}:{number}: record must be an object")
            yield record


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class Corpus:
    """Unique paragraphs grouped by title, in first-seen order.

    Paragraph IDs are zero-based positions within each article.
    """

    articles: dict[str, list[str]] = field(default_factory=dict)
    locations: dict[tuple[str, str], tuple[str, int]] = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)

    def add(self, title: str, text: str) -> tuple[str, int]:
        key = (title, normalize(text))
        if key not in self.locations:
            paragraphs = self.articles.setdefault(title, [])
            self.locations[key] = (document_id(title), len(paragraphs))
            paragraphs.append(key[1])
        return self.locations[key]

    def locate(self, title: str, text: str) -> tuple[str, int]:
        return self.locations[(title, normalize(text))]

    def documents(self) -> Iterator[dict]:
        for title, paragraphs in self.articles.items():
            article_id = document_id(title)
            yield {
                "_id": article_id,
                "article_id": article_id,
                "title": title,
                "paragraphs": list(paragraphs),
            }

    def snapshot(self) -> dict:
        return {
            "name": (
                "musique_v1.0 (musique_ans + musique_full train/dev/test "
                "paragraphs, IRCoT open-domain corpus)"
            ),
            "source_files": self.sources,
            "paragraph_occurrences": sum(s["paragraphs"] for s in self.sources),
            "unique_paragraphs": len(self.locations),
            "documents": len(self.articles),
            "grouping": (
                "dedupe on (title, whitespace-normalized text); one article per "
                "title with zero-based paragraphs in first-seen order across "
                "source files"
            ),
            "document_id": "msq- + first 16 hex of sha256(title)",
        }


def build_corpus(data_dir: Path, *, hash_files: bool = True) -> Corpus:
    corpus = Corpus()
    titles: dict[str, str] = {}
    for filename in CORPUS_FILES:
        path = data_dir / filename
        records = paragraphs = 0
        for record in read_jsonl(path):
            records += 1
            for paragraph in record["paragraphs"]:
                paragraphs += 1
                title = paragraph["title"]
                article_id, _ = corpus.add(title, paragraph["paragraph_text"])
                if titles.setdefault(article_id, title) != title:
                    raise ValueError(f"document ID collision: {article_id}")
        corpus.sources.append(
            {
                "filename": filename,
                "sha256": file_sha256(path) if hash_files else None,
                "records": records,
                "paragraphs": paragraphs,
            }
        )
    return corpus
