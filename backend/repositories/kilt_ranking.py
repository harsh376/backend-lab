"""KILT link expansion: follow anchors from the most relevant seed paragraphs."""

from collections import Counter
from urllib.parse import unquote

from backend.repositories.article_ranking import words

SEED_LIMIT = 3
PARAGRAPH_LIMIT = 5
LINK_LIMIT = 100


def related_titles(query: str, hits: list[dict]) -> list[str]:
    """Collect links from the most relevant paragraphs of the first three hits."""
    terms = set(words(query))
    titles: Counter[str] = Counter()
    for seed_rank, hit in enumerate(hits[:SEED_LIMIT], start=1):
        source = hit["_source"]
        paragraphs = []
        for index, paragraph in enumerate(source.get("text", [])):
            tokens = set(words(paragraph))
            # Prefer focused paragraphs over long paragraphs with incidental
            # matches. Seed rank limits the influence of less reliable articles.
            relevance = len(terms & tokens) / (1 + len(tokens) ** 0.3)
            paragraphs.append((relevance, index))
        selected = {
            index: relevance
            for relevance, index in sorted(paragraphs, reverse=True)[:PARAGRAPH_LIMIT]
            if relevance > 0
        }
        for anchor in source.get("anchors", []):
            paragraph_id = anchor.get("paragraph_id")
            if paragraph_id not in selected:
                continue
            title = unquote(anchor.get("href", "")).split("#", 1)[0].replace("_", " ")
            if title and not title.startswith(("wikt:", "File:", "Category:")):
                titles[title] += selected[paragraph_id] / seed_rank
    return [title for title, _ in titles.most_common(LINK_LIMIT)]
