"""Dense and sparse retrievers."""

from __future__ import annotations

import math
from collections import defaultdict

from rag_engine.core.models import Candidate, DistanceMetric, MetadataFilter
from rag_engine.core.protocols import EmbeddingProvider, VectorStore, score_kind_for_metric
from rag_engine.retrieval.lexical import LexicalTokenizer
from rag_engine.storage.sqlite import SQLiteStore


def rank_candidates(
    scored: list[tuple[str, float]], *, higher_is_better: bool = True
) -> list[Candidate]:
    """Sort deterministically (score, then chunk ID) and assign 1-based ranks."""
    ordered = sorted(scored, key=lambda item: (-item[1] if higher_is_better else item[1], item[0]))
    return [
        Candidate(chunk_id=cid, score=score, rank=i) for i, (cid, score) in enumerate(ordered, 1)
    ]


class DenseRetriever:
    name = "dense"

    def __init__(
        self,
        embedder: EmbeddingProvider,
        vectors: VectorStore,
        metric: DistanceMetric = DistanceMetric.COSINE,
    ) -> None:
        self._embedder = embedder
        self._vectors = vectors
        self._metric = metric
        self.score_kind = score_kind_for_metric(metric)

    def retrieve(
        self, query: str, collection: str, limit: int, filters: MetadataFilter | None = None
    ) -> list[Candidate]:
        vector = self._embedder.embed_query(query)
        hits = self._vectors.search(collection, vector, limit, filters)
        return rank_candidates(hits, higher_is_better=self._metric is not DistanceMetric.EUCLIDEAN)


class BM25Retriever:
    """Okapi BM25 over the SQLite inverted index.

    Uses the non-negative IDF variant ``log(1 + (N - df + 0.5) / (df + 0.5))``. Repeated query terms
    are counted once. Statistics (N, average length, document frequencies) are per collection.
    """

    name = "sparse"
    score_kind = "bm25"

    def __init__(
        self, store: SQLiteStore, tokenizer: LexicalTokenizer, *, k1: float = 1.2, b: float = 0.75
    ) -> None:
        self._store = store
        self._tokenizer = tokenizer
        self.k1 = k1
        self.b = b

    def retrieve(
        self, query: str, collection: str, limit: int, filters: MetadataFilter | None = None
    ) -> list[Candidate]:
        terms = list(dict.fromkeys(self._tokenizer.tokenize(query)))
        if not terms:
            return []
        total, avg_length = self._store.lexical_stats(collection)
        if total == 0:
            return []
        df = self._store.document_frequencies(collection, terms)
        idf = {t: math.log(1.0 + (total - n + 0.5) / (n + 0.5)) for t, n in df.items()}
        scores: dict[str, float] = defaultdict(float)
        avg_length = avg_length or 1.0
        for chunk_id, term, tf, length in self._store.postings(collection, list(df), filters):
            norm = self.k1 * (1.0 - self.b + self.b * length / avg_length)
            scores[chunk_id] += idf[term] * tf * (self.k1 + 1.0) / (tf + norm)
        return rank_candidates(list(scores.items()))[:limit]
