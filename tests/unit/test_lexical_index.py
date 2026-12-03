"""The cached in-memory BM25 index must score exactly like BM25 computed directly in SQL, and
must never serve results from a stale version of a collection."""

from __future__ import annotations

import random
import sqlite3
import threading
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.core.models import Candidate, MetadataFilter
from rag_engine.retrieval.lexical_index import BM25Index
from rag_engine.retrieval.retrievers import BM25Retriever, rank_candidates
from rag_engine.storage.sqlite import MIGRATIONS, LexicalSnapshot, SQLiteStore

WORDS = [f"w{i}" for i in range(40)]


def reference_bm25(
    store: SQLiteStore,
    retriever: BM25Retriever,
    query: str,
    collection: str,
    limit: int,
    filters: MetadataFilter | None = None,
) -> list[Candidate]:
    """BM25 aggregated in SQL on every query: the implementation before the in-memory index.

    The arithmetic mirrors the index operation for operation (weight first, then idf, terms summed
    in sorted order), so scores agree bitwise and exact ties are broken by chunk ID in both.
    """
    terms = list(dict.fromkeys(retriever._tokenizer.tokenize(query)))
    total, avg_length = store.lexical_stats(collection)
    if not terms or total == 0:
        return []
    df = store.document_frequencies(collection, terms)
    idf = {t: float(np.log1p((total - n + 0.5) / (n + 0.5))) for t, n in df.items()}
    scores: dict[str, float] = defaultdict(float)
    avg_length = avg_length or 1.0
    k1, b = retriever.k1, retriever.b
    rows = sorted(store.postings(collection, list(df), filters), key=lambda row: row[1])
    for chunk_id, term, tf, length in rows:
        norm = k1 * (1.0 - b + b * length / avg_length)
        scores[chunk_id] += idf[term] * (tf * (k1 + 1.0) / (tf + norm))
    return rank_candidates(list(scores.items()))[:limit]


def assert_same_ranking(actual: list[Candidate], expected: list[Candidate]) -> None:
    assert [c.chunk_id for c in actual] == [c.chunk_id for c in expected]
    for a, e in zip(actual, expected, strict=True):
        assert a.score == pytest.approx(e.score, rel=1e-9)


@pytest.fixture
def random_corpus(tmp_path: Path) -> Iterator[RAGEngine]:
    """Short documents over a small vocabulary: many shared terms, repeated terms and exact ties."""
    rng = random.Random(7)
    chunking = {"strategy": "fixed", "max_tokens": 24, "overlap_tokens": 0}
    with make_engine(tmp_path, chunking=chunking) as rag:
        rag.create_collection("docs")
        for i in range(120):
            words = [rng.choice(WORDS[: rng.randint(5, 40)]) for _ in range(rng.randint(1, 60))]
            rag.ingest_bytes(
                "docs", " ".join(words).encode(), f"d{i}.txt", metadata={"group": f"g{i % 3}"}
            )
        yield rag


class TestEquivalenceWithSqlScoring:
    def test_random_queries(self, random_corpus: RAGEngine) -> None:
        rng = random.Random(11)
        store, sparse = random_corpus.store, random_corpus.sparse
        assert sum(1 for _ in store.chunk_ids("docs")) > 120  # several chunks per document
        for _ in range(200):
            query = " ".join(rng.choice([*WORDS, "absent"]) for _ in range(rng.randint(1, 6)))
            limit = rng.choice([1, 3, 10, 50, 1000])
            assert_same_ranking(
                sparse.retrieve(query, "docs", limit),
                reference_bm25(store, sparse, query, "docs", limit),
            )

    @pytest.mark.parametrize(
        "filters", [{"group": "g1"}, {"group": ["g0", "g2"]}, {"group": []}, {"group": "none"}]
    )
    def test_metadata_filters(self, random_corpus: RAGEngine, filters: MetadataFilter) -> None:
        store, sparse = random_corpus.store, random_corpus.sparse
        for query in ["w0 w1", "w3 w3 w7 w30", "w39"]:
            assert_same_ranking(
                sparse.retrieve(query, "docs", 20, filters),
                reference_bm25(store, sparse, query, "docs", 20, filters),
            )

    def test_document_id_filter(self, random_corpus: RAGEngine) -> None:
        store, sparse = random_corpus.store, random_corpus.sparse
        doc_ids = [d.id for d in random_corpus.list_documents("docs")[:4]]
        filters: MetadataFilter = {"document_id": doc_ids}
        hits = sparse.retrieve("w0 w1 w2", "docs", 100, filters)
        assert hits
        assert_same_ranking(hits, reference_bm25(store, sparse, "w0 w1 w2", "docs", 100, filters))

    def test_query_term_order_does_not_change_scores(self, random_corpus: RAGEngine) -> None:
        """Scores are summed in a fixed term order, so exact ties stay exact and are broken by ID."""
        rng = random.Random(12)
        sparse = random_corpus.sparse
        for _ in range(200):
            terms = list(dict.fromkeys(rng.choice(WORDS) for _ in range(rng.randint(2, 6))))
            forward = sparse.retrieve(" ".join(terms), "docs", 1000)
            backward = sparse.retrieve(" ".join(reversed(terms)), "docs", 1000)
            assert [(c.chunk_id, c.score) for c in forward] == [
                (c.chunk_id, c.score) for c in backward
            ]

    def test_empty_and_unknown(self, random_corpus: RAGEngine) -> None:
        sparse = random_corpus.sparse
        assert sparse.retrieve("", "docs", 10) == []
        assert sparse.retrieve("absent", "docs", 10) == []
        assert sparse.retrieve("w1", "docs", 0) == []
        random_corpus.create_collection("empty")
        assert sparse.retrieve("w1", "empty", 10) == []


def test_ties_at_the_cutoff_are_broken_by_chunk_id() -> None:
    snapshot = LexicalSnapshot.from_postings(
        1,
        ["a", "b", "c", "d"],
        [2, 2, 2, 2],
        [("x", "a", 1), ("x", "b", 1), ("x", "c", 1), ("x", "d", 2)],
    )
    index = BM25Index(snapshot, k1=1.2, b=0.75)
    hits = index.search(["x"], 2)
    # "d" wins; a, b and c tie and all are returned so the caller can break the tie by ID.
    assert sorted(cid for cid, _ in hits) == ["a", "b", "c", "d"]
    assert [c.chunk_id for c in rank_candidates(hits)[:2]] == ["d", "a"]
    assert index.document_frequency("x") == 4 and index.document_frequency("y") == 0


class TestInvalidation:
    def test_ingest_and_delete_are_visible_immediately(self, engine: RAGEngine) -> None:
        sparse = engine.sparse
        assert sparse.retrieve("zebra", "docs", 10) == []
        first = engine.ingest_bytes("docs", b"zebra crossing", "a.txt")
        assert len(sparse.retrieve("zebra", "docs", 10)) == 1
        revision = sparse.index("docs").revision
        engine.ingest_bytes("docs", b"zebra stripes", "b.txt")
        assert len(sparse.retrieve("zebra", "docs", 10)) == 2
        assert sparse.index("docs").revision > revision
        engine.delete_document("docs", first.document_id or "")
        assert len(sparse.retrieve("zebra", "docs", 10)) == 1

    def test_unchanged_collection_reuses_the_index(self, engine: RAGEngine) -> None:
        engine.ingest_bytes("docs", b"zebra crossing", "a.txt")
        assert engine.sparse.index("docs") is engine.sparse.index("docs")

    def test_recreated_collection_does_not_reuse_a_stale_index(self, engine: RAGEngine) -> None:
        engine.ingest_bytes("docs", b"zebra crossing", "a.txt")
        assert engine.sparse.retrieve("zebra", "docs", 10)
        # Bypass the engine, which would evict the cache: only the revision protects us here.
        engine.store.delete_collection("docs")
        engine.create_collection("docs")
        assert engine.sparse.retrieve("zebra", "docs", 10) == []

    def test_writes_from_another_connection_invalidate(self, engine: RAGEngine) -> None:
        item = engine.ingest_bytes("docs", b"zebra crossing", "a.txt")
        engine.ingest_bytes("docs", b"zebra stripes", "b.txt")
        assert len(engine.sparse.retrieve("zebra", "docs", 10)) == 2
        other = SQLiteStore(engine.settings.sqlite_path)  # a second connection, as another process
        try:
            other.delete_document("docs", item.document_id or "")
        finally:
            other.close()
        assert len(engine.sparse.retrieve("zebra", "docs", 10)) == 1


def random_text(rng: random.Random, extra: str = "") -> bytes:
    words = [rng.choice(WORDS[: rng.randint(5, 40)]) for _ in range(rng.randint(1, 60))]
    return f"{' '.join(words)} {extra}".encode()


def assert_matches_reference(engine: RAGEngine, rng: random.Random, queries: int = 40) -> None:
    store, sparse = engine.store, engine.sparse
    for _ in range(queries):
        query = " ".join(rng.choice([*WORDS, "absent"]) for _ in range(rng.randint(1, 6)))
        limit = rng.choice([1, 3, 10, 50, 1000])
        assert_same_ranking(
            sparse.retrieve(query, "docs", limit),
            reference_bm25(store, sparse, query, "docs", limit),
        )


@pytest.fixture
def snapshot_count(random_corpus: RAGEngine, monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    """Build the index once, then count every later full rebuild from SQLite."""
    random_corpus.sparse.index("docs")
    calls = 0
    original = random_corpus.store.lexical_snapshot

    def counting(collection: str) -> LexicalSnapshot:
        nonlocal calls
        calls += 1
        return original(collection)

    monkeypatch.setattr(random_corpus.store, "lexical_snapshot", counting)
    return lambda: calls


class TestIncrementalUpdates:
    """Writes made through the engine update the cached index in place instead of rebuilding it."""

    def test_ingestion(self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]) -> None:
        rng = random.Random(21)
        for i in range(30):
            random_corpus.ingest_bytes("docs", random_text(rng), f"new{i}.txt")
            if i % 7 == 0:
                assert_matches_reference(random_corpus, rng, queries=5)
        assert_matches_reference(random_corpus, rng)
        assert snapshot_count() == 0

    def test_new_versions_replace_old_postings(
        self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]
    ) -> None:
        rng = random.Random(22)
        random_corpus.ingest_bytes("docs", random_text(rng, "oldversion"), "d4.txt")
        assert random_corpus.sparse.retrieve("oldversion", "docs", 10)
        for i in range(0, 120, 4):
            item = random_corpus.ingest_bytes("docs", random_text(rng), f"d{i}.txt")
            assert item.status.value == "updated"
        assert random_corpus.sparse.retrieve("oldversion", "docs", 10) == []
        assert_matches_reference(random_corpus, rng)
        assert snapshot_count() == 0

    def test_deletion(self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]) -> None:
        rng = random.Random(23)
        for document in random_corpus.list_documents("docs", limit=40):
            random_corpus.delete_document("docs", document.id)
            if rng.random() < 0.2:
                assert_matches_reference(random_corpus, rng, queries=5)
        assert_matches_reference(random_corpus, rng)
        assert snapshot_count() == 0

    @pytest.mark.parametrize("filters", [{"group": "g1"}, {"group": ["g0", "g2"]}])
    def test_metadata_filters(
        self,
        random_corpus: RAGEngine,
        snapshot_count: Callable[[], int],
        filters: MetadataFilter,
    ) -> None:
        rng = random.Random(24)
        for i in range(20):
            random_corpus.ingest_bytes(
                "docs", random_text(rng), f"f{i}.txt", metadata={"group": f"g{i % 3}"}
            )
        for document in random_corpus.list_documents("docs", limit=15):
            random_corpus.delete_document("docs", document.id)
        store, sparse = random_corpus.store, random_corpus.sparse
        for query in ["w0 w1", "w3 w3 w7 w30", "w39"]:
            assert_same_ranking(
                sparse.retrieve(query, "docs", 20, filters),
                reference_bm25(store, sparse, query, "docs", 20, filters),
            )
        assert snapshot_count() == 0

    def test_many_small_writes_stay_compact(
        self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]
    ) -> None:
        """A query after every write must not leave an ever-growing list of segments behind."""
        rng = random.Random(25)
        documents = random_corpus.list_documents("docs", limit=1000)
        for i in range(150):
            if i % 3 == 0 and documents:
                random_corpus.delete_document("docs", documents.pop().id)
            else:
                random_corpus.ingest_bytes("docs", random_text(rng), f"s{i}.txt")
            assert_matches_reference(random_corpus, rng, queries=2)
        index = random_corpus.sparse.index("docs")
        assert index.segment_count <= 8
        assert index.dead_fraction <= 0.25
        assert snapshot_count() == 0

    def test_interleaved_foreign_write_forces_a_rebuild(
        self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]
    ) -> None:
        rng = random.Random(26)
        victim = random_corpus.list_documents("docs", limit=1)[0]
        other = SQLiteStore(random_corpus.settings.sqlite_path)  # another process
        try:
            other.delete_document("docs", victim.id)
        finally:
            other.close()
        # Our write lands on top of the foreign one: applying only our delta would keep the
        # deleted document's postings, so the index must notice the gap and rebuild.
        random_corpus.ingest_bytes("docs", random_text(rng), "after-foreign.txt")
        assert_matches_reference(random_corpus, rng)
        assert snapshot_count() == 1

    def test_queries_during_concurrent_writes(
        self, random_corpus: RAGEngine, snapshot_count: Callable[[], int]
    ) -> None:
        """Queries racing with writes neither fail nor trigger rebuilds, and the end state is exact."""
        rng = random.Random(27)
        texts = [random_text(rng) for _ in range(60)]
        victims = [d.id for d in random_corpus.list_documents("docs", limit=20)]
        done = threading.Event()
        errors: list[BaseException] = []

        def write() -> None:
            try:
                for i, text in enumerate(texts):
                    random_corpus.ingest_bytes("docs", text, f"c{i}.txt")
                    if i % 3 == 0 and victims:
                        random_corpus.delete_document("docs", victims.pop())
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()

        writer = threading.Thread(target=write)
        writer.start()
        queries = 0
        while not done.is_set():
            random_corpus.sparse.retrieve("w1 w2 w3", "docs", 10)
            random_corpus.sparse.retrieve("w4", "docs", 10, {"group": "g1"})
            queries += 1
        writer.join()
        assert not errors
        assert queries > 0
        assert_matches_reference(random_corpus, rng)
        assert snapshot_count() == 0


def test_applying_a_delta_matches_a_fresh_build() -> None:
    rng = random.Random(31)

    def tf(n: int) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for _ in range(n):
            counts[rng.choice(WORDS[:12])] += 1
        return dict(counts)

    chunks = {f"c{i:03d}": tf(rng.randint(1, 15)) for i in range(60)}

    def snapshot(revision: int, live: dict[str, dict[str, int]]) -> LexicalSnapshot:
        ids = sorted(live)
        return LexicalSnapshot.from_postings(
            revision,
            ids,
            [sum(live[c].values()) for c in ids],
            ((t, c, n) for c in ids for t, n in live[c].items()),
        )

    index = BM25Index(snapshot(1, chunks), k1=1.2, b=0.75)
    added = {f"n{i:03d}": tf(rng.randint(1, 15)) for i in range(25)}
    added["c007"] = tf(4)  # a chunk ID that is already live is replaced, not duplicated
    removed = ["c001", "c002", "c030", "missing"]
    index.apply(2, added=list(added.items()), removed=removed)
    expected_chunks = {c: t for c, t in chunks.items() if c not in removed} | added
    expected = BM25Index(snapshot(2, expected_chunks), k1=1.2, b=0.75)

    assert index.revision == 2
    assert index.size == expected.size
    for term in [*WORDS[:12], "absent"]:
        assert index.document_frequency(term) == expected.document_frequency(term)
        for query in ([term], [term, "w3"], WORDS[:12]):
            assert_same_ranking(
                rank_candidates(index.search(query, 1000)),
                rank_candidates(expected.search(query, 1000)),
            )


def test_upgrade_from_schema_v1(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(f"BEGIN; {MIGRATIONS[0]} PRAGMA user_version = 1; COMMIT;")
    conn.close()
    store = SQLiteStore(path)
    try:
        assert store.schema_version == len(MIGRATIONS) == 3
        assert store.collection_revision("anything") == 0
    finally:
        store.close()


def test_snapshot_matches_the_stored_postings(random_corpus: RAGEngine) -> None:
    store = random_corpus.store
    snapshot = store.lexical_snapshot("docs")
    with store._lock:
        rows = store._conn.execute(
            "SELECT term, chunk_id, tf FROM postings WHERE collection = 'docs'"
        ).fetchall()
        chunks = store._conn.execute(
            "SELECT id, lexical_length FROM chunks WHERE collection = 'docs'"
        ).fetchall()
    expected = LexicalSnapshot.from_postings(
        snapshot.revision, [c for c, _ in chunks], [n for _, n in chunks], rows
    )
    assert snapshot.chunk_ids == expected.chunk_ids and snapshot.lengths == expected.lengths
    assert snapshot.terms == expected.terms and snapshot.postings_count == len(rows)
    assert snapshot.offsets.tolist() == expected.offsets.tolist()
    for j in range(len(snapshot.terms)):
        lo, hi = snapshot.offsets[j], snapshot.offsets[j + 1]
        got = sorted(
            zip(snapshot.positions[lo:hi].tolist(), snapshot.tfs[lo:hi].tolist(), strict=True)
        )
        want = sorted(
            zip(expected.positions[lo:hi].tolist(), expected.tfs[lo:hi].tolist(), strict=True)
        )
        assert got == want


def test_snapshot_of_an_empty_collection(random_corpus: RAGEngine) -> None:
    random_corpus.create_collection("empty")
    snapshot = random_corpus.store.lexical_snapshot("empty")
    assert snapshot.terms == [] and snapshot.postings_count == 0
    assert snapshot.offsets.tolist() == [0]
