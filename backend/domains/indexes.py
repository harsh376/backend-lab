"""Names of the search indexes, which also select the corpus a request uses."""

from enum import StrEnum


class IndexName(StrEnum):
    """One member per corpus.

    The value identifies the corpus in requests and dataset manifests, and is the
    default Elasticsearch index name (KILT_INDEX and MUSIQUE_INDEX override it).
    """

    KILT = "kilt"
    MUSIQUE = "musique"
