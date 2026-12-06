"""Dense and sparse retrievers."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from rag_engine.core.models import Candidate, DistanceMetric, MetadataFilter
from rag_engine.core.protocols import EmbeddingProvider, VectorStore, score_kind_for_metric
from rag_engine.retrieval.lexical import LexicalTokenizer
from rag_engine.retrieval.lexical_index import BM25Index, LexicalChunk
from rag_engine.storage.metadata import MetadataStore

logger = logging.getLogger(__name__)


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
        self,
        query: str,
        collection: str,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[Candidate]:
        vector = self._embedder.embed_query(query)
        hits = self._vectors.search(collection, vector, limit, filters, access_groups)
        return rank_candidates(hits, higher_is_better=self._metric is not DistanceMetric.EUCLIDEAN)


class BM25Retriever:
    """Okapi BM25 over an in-memory copy of the SQLite inverted index.

    Uses the non-negative IDF variant ``log(1 + (N - df + 0.5) / (df + 0.5))``. Repeated query terms
    are counted once. Statistics (N, average length, document frequencies) are per collection.

    One :class:`BM25Index` is cached per collection. Writes made through :meth:`writing` (the
    engine's ingestion and deletion) update it in place. Any other change of the collection's
    revision, such as a write from another process, makes the next query rebuild it from SQLite.
    The revision check is a single indexed SQLite lookup per query.
    """

    name = "sparse"
    score_kind = "bm25"

    def __init__(
        self, store: MetadataStore, tokenizer: LexicalTokenizer, *, k1: float = 1.2, b: float = 0.75
    ) -> None:
        self._store = store
        self._tokenizer = tokenizer
        self.k1 = k1
        self.b = b
        self._indexes: dict[str, BM25Index] = {}
        self._build_lock = threading.Lock()

    def index(self, collection: str) -> BM25Index:
        """Return an index that is current for ``collection``, rebuilding it if needed."""
        revision = self._store.collection_revision(collection)
        cached = self._indexes.get(collection)
        if cached is not None and cached.revision == revision:
            return cached
        with self._build_lock:
            cached = self._indexes.get(collection)
            if cached is not None and cached.revision == self._store.collection_revision(
                collection
            ):
                return cached
            start = time.perf_counter()
            index = BM25Index(self._store.lexical_snapshot(collection), k1=self.k1, b=self.b)
            self._indexes[collection] = index
            logger.debug(
                "built BM25 index for %r: %d chunks, %d terms, %d postings in %.0f ms",
                collection,
                index.size,
                len(index.vocab),
                index.postings_count,
                (time.perf_counter() - start) * 1000.0,
            )
            return index

    def evict(self, collection: str) -> None:
        """Drop the cached index of a collection (e.g. after deleting it)."""
        self._indexes.pop(collection, None)

    @contextmanager
    def writing(self, collection: str) -> Iterator[Callable[..., None]]:
        """Wrap one SQLite write so the cached index can apply it as a delta.

        The body performs exactly one write (one revision bump) and then calls the yielded
        function with the chunks it added (ID, term frequencies) and the chunk IDs it removed.
        Queries wait for the body, so none of them sees the new revision before the delta and
        rebuilds needlessly. If the revision did not advance by exactly one (another process wrote
        too), the cached index is dropped and rebuilt on the next query.
        """
        with self._build_lock:

            def record(*, added: Sequence[LexicalChunk] = (), removed: Sequence[str] = ()) -> None:
                cached = self._indexes.get(collection)
                if cached is None:
                    return
                revision = self._store.collection_revision(collection)
                if revision == cached.revision:
                    return  # nothing was written
                if revision != cached.revision + 1:
                    self._indexes.pop(collection, None)
                    return
                try:
                    cached.apply(revision, added=added, removed=removed)
                except Exception:  # the write is committed; the cache must not serve it stale
                    logger.exception("could not update the BM25 index of %r", collection)
                    self._indexes.pop(collection, None)

            yield record

    def retrieve(
        self,
        query: str,
        collection: str,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[Candidate]:
        terms = list(dict.fromkeys(self._tokenizer.tokenize(query)))
        if not terms:
            return []
        index = self.index(collection)
        allowed = (
            self._store.filtered_chunk_ids(collection, filters, access_groups)
            if filters or access_groups is not None
            else None
        )
        return rank_candidates(index.search(terms, limit, allowed))[:limit]

    def score_ids(self, query: str, collection: str, chunk_ids: Sequence[str]) -> dict[str, float]:
        """BM25 scores of ``query`` for the given chunks only; chunks without a match are left out.

        Collection statistics are those of the whole collection, so the scores equal the ones a
        full search gives these chunks.
        """
        terms = list(dict.fromkeys(self._tokenizer.tokenize(query)))
        if not terms or not chunk_ids:
            return {}
        index = self.index(collection)
        return dict(index.search(terms, len(chunk_ids), list(chunk_ids)))
