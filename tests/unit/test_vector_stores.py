"""The vector store contract, run against every store available here.

The in-memory store always runs; embedded Qdrant when ``qdrant-client`` is installed; pgvector
(with an HNSW index and with exact search) when ``RAG_ENGINE_TEST_POSTGRES_DSN`` names a database
that provides the extension. With ``RAG_ENGINE_TEST_VECTORS=pgvector`` a missing extension fails
instead of skipping.
"""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from helpers import TEST_VECTORS, make_pgvector_store, make_settings, pgvector_available
from rag_engine.core.errors import ConfigurationError, VectorStoreError
from rag_engine.core.models import DistanceMetric
from rag_engine.core.protocols import VectorRecord, VectorStore
from rag_engine.factory import build_vector_store
from rag_engine.storage.pgvector import vector_literal
from rag_engine.storage.vectors import InMemoryVectorStore

PGVECTOR = pgvector_available()
if TEST_VECTORS == "pgvector" and not PGVECTOR:
    raise RuntimeError("RAG_ENGINE_TEST_VECTORS=pgvector, but the database has no pgvector")
needs_pgvector = pytest.mark.skipif(not PGVECTOR, reason="needs a test database with pgvector")
HAS_QDRANT = importlib.util.find_spec("qdrant_client") is not None

STORES = [
    pytest.param("memory", id="memory"),
    pytest.param(
        "qdrant",
        id="qdrant",
        marks=pytest.mark.skipif(not HAS_QDRANT, reason="needs qdrant-client"),
    ),
    pytest.param("pgvector-hnsw", id="pgvector-hnsw", marks=needs_pgvector),
    pytest.param("pgvector-exact", id="pgvector-exact", marks=needs_pgvector),
]

IDS = [str(uuid.UUID(int=i + 1)) for i in range(8)]


def vec(*values: float) -> np.ndarray:
    return np.array(values, dtype=np.float32)


def _open(kind: str, tmp_path: Path) -> VectorStore:
    if kind == "memory":
        return InMemoryVectorStore()
    if kind == "qdrant":
        from rag_engine.storage.vectors import QdrantVectorStore

        return QdrantVectorStore(path=tmp_path / "qdrant", prefix="t_")
    return make_pgvector_store(index=kind.removeprefix("pgvector-"))


@pytest.fixture(params=STORES)
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[VectorStore]:
    opened = _open(request.param, tmp_path)
    try:
        yield opened
    finally:
        opened.close()


def ids_of(hits: list[tuple[str, float]]) -> list[str]:
    return [point_id for point_id, _ in hits]


def test_collection_lifecycle(store: VectorStore) -> None:
    assert not store.collection_exists("a")
    assert store.count("a") == 0
    store.delete("a", [IDS[0]])  # deleting from a missing collection is a no-op
    store.create_collection("a", 2, DistanceMetric.COSINE)
    store.create_collection("a", 2, DistanceMetric.COSINE)  # idempotent
    assert store.collection_exists("a")
    store.drop_collection("a")
    store.drop_collection("a")
    assert not store.collection_exists("a")


def test_upsert_replaces_and_collections_are_isolated(store: VectorStore) -> None:
    store.create_collection("a", 2, DistanceMetric.COSINE)
    store.create_collection("b-2", 2, DistanceMetric.COSINE)
    store.upsert("a", [VectorRecord(IDS[0], vec(1, 0), {"document_id": "d1", "user": {}})])
    store.upsert("a", [VectorRecord(IDS[0], vec(0, 1), {"document_id": "d1", "user": {}})])
    store.upsert("b-2", [VectorRecord(IDS[1], vec(1, 0), {"document_id": "d2", "user": {}})])
    assert store.count("a") == 1 and store.count("b-2") == 1
    hits = store.search("a", vec(0, 1), 5)
    assert ids_of(hits) == [IDS[0]] and hits[0][1] == pytest.approx(1.0, abs=1e-5)
    assert ids_of(store.search("b-2", vec(0, 1), 5)) == [IDS[1]]
    store.delete("a", [IDS[0], IDS[5]])
    assert store.count("a") == 0 and store.count("b-2") == 1
    with pytest.raises(VectorStoreError):
        store.upsert("missing", [VectorRecord(IDS[2], vec(1, 0), {"user": {}})])


def _three(store: VectorStore) -> None:
    store.create_collection("a", 2, DistanceMetric.COSINE)
    store.upsert(
        "a",
        [
            VectorRecord(IDS[0], vec(1, 0), {"document_id": "d1", "user": {"lang": "en", "n": 1}}),
            VectorRecord(
                IDS[1], vec(0.9, 0.1), {"document_id": "d2", "user": {"lang": "fr", "n": True}}
            ),
            VectorRecord(
                IDS[2],
                vec(0.8, 0.2),
                {"document_id": "d3", "user": {"lang": "de", "n": 2}, "access": ["g1"]},
            ),
        ],
    )


def test_metadata_filters(store: VectorStore) -> None:
    _three(store)
    q = vec(1, 0)
    assert ids_of(store.search("a", q, 5)) == [IDS[0], IDS[1], IDS[2]]
    assert ids_of(store.search("a", q, 2)) == [IDS[0], IDS[1]]
    assert ids_of(store.search("a", q, 5, {"lang": "fr"})) == [IDS[1]]
    assert ids_of(store.search("a", q, 5, {"lang": ["de", "en"]})) == [IDS[0], IDS[2]]
    assert ids_of(store.search("a", q, 5, {"n": True})) == [IDS[1]]  # not the number 1
    assert ids_of(store.search("a", q, 5, {"n": 1})) == [IDS[0]]  # not True
    assert ids_of(store.search("a", q, 5, {"document_id": "d3"})) == [IDS[2]]
    assert ids_of(store.search("a", q, 5, {"document_id": ["d1", "d3"], "lang": "de"})) == [IDS[2]]
    assert store.search("a", q, 5, {"lang": "xx"}) == []


def test_access_groups(store: VectorStore) -> None:
    _three(store)
    q = vec(1, 0)
    assert ids_of(store.search("a", q, 5, access_groups=None)) == [IDS[0], IDS[1], IDS[2]]
    assert ids_of(store.search("a", q, 5, access_groups=frozenset())) == [IDS[0], IDS[1]]
    assert ids_of(store.search("a", q, 5, access_groups=frozenset({"g2"}))) == [IDS[0], IDS[1]]
    assert ids_of(store.search("a", q, 5, access_groups=frozenset({"g2", "g1"}))) == IDS[:3]
    assert ids_of(store.search("a", q, 5, {"lang": "de"}, frozenset({"g1"}))) == [IDS[2]]


def test_set_payload_replaces_and_skips_missing(store: VectorStore) -> None:
    _three(store)
    store.set_payload(
        "a", [IDS[0], IDS[7]], {"document_id": "d1", "user": {"lang": "it"}, "access": ["g9"]}
    )
    q = vec(1, 0)
    assert ids_of(store.search("a", q, 5, {"lang": "it"})) == [IDS[0]]
    assert store.search("a", q, 5, {"lang": "en"}) == []
    assert IDS[0] not in ids_of(store.search("a", q, 5, access_groups=frozenset()))
    assert store.count("a") == 3
    store.set_payload("a", [IDS[2]], {"document_id": "d3", "user": {"lang": "de"}})
    assert IDS[2] in ids_of(store.search("a", q, 5, access_groups=frozenset()))


@pytest.mark.parametrize("metric", list(DistanceMetric))
def test_scores_match_the_in_memory_store(store: VectorStore, metric: DistanceMetric) -> None:
    rng = np.random.default_rng(7)
    vectors = rng.normal(size=(12, 8)).astype(np.float32)
    records = [
        VectorRecord(str(uuid.UUID(int=100 + i)), v, {"user": {}}) for i, v in enumerate(vectors)
    ]
    reference = InMemoryVectorStore()
    for target in (store, reference):
        target.create_collection("m", 8, metric)
        target.upsert("m", records)
    query = rng.normal(size=8).astype(np.float32)
    expected = reference.search("m", query, 5)
    actual = store.search("m", query, 5)
    assert ids_of(actual) == ids_of(expected)
    assert [s for _, s in actual] == pytest.approx([s for _, s in expected], rel=1e-4, abs=1e-4)


# -- pgvector only ------------------------------------------------------------------------


@needs_pgvector
def test_pgvector_hnsw_recall_against_exact_search() -> None:
    rng = np.random.default_rng(11)
    vectors = rng.normal(size=(2000, 64)).astype(np.float32)
    rare = set(range(0, 2000, 150))  # 14 points carry the rare label
    records = [
        VectorRecord(
            str(uuid.UUID(int=i + 1)),
            v,
            {"document_id": f"d{i}", "user": {"kind": "rare" if i in rare else "common"}},
        )
        for i, v in enumerate(vectors)
    ]
    hnsw, exact = make_pgvector_store("hnsw"), make_pgvector_store("exact")
    try:
        for target in (hnsw, exact):
            target.create_collection("r", 64, DistanceMetric.COSINE)
            target.upsert("r", records)
        found = total = 0
        for query in rng.normal(size=(30, 64)).astype(np.float32):
            truth = set(ids_of(exact.search("r", query, 10)))
            found += len(truth & set(ids_of(hnsw.search("r", query, 10))))
            total += len(truth)
        assert found / total >= 0.95
        # A selective filter still fills the limit, in the exact order.
        query = rng.normal(size=64).astype(np.float32)
        filtered = hnsw.search("r", query, 10, {"kind": "rare"})
        assert len(filtered) == 10
        assert ids_of(filtered) == ids_of(exact.search("r", query, 10, {"kind": "rare"}))
    finally:
        hnsw.close()
        exact.close()


@needs_pgvector
def test_pgvector_refuses_long_names_and_wide_hnsw_vectors() -> None:
    store = make_pgvector_store("hnsw")
    try:
        with pytest.raises(VectorStoreError, match="longer than 63 bytes"):
            store.create_collection("x" * 60, 4, DistanceMetric.COSINE)
        with pytest.raises(VectorStoreError, match='index = "exact"'):
            store.create_collection("wide", 4096, DistanceMetric.COSINE)
        assert not store.collection_exists("wide")
    finally:
        store.close()
    exact = make_pgvector_store("exact")
    try:
        exact.create_collection("wide", 4096, DistanceMetric.DOT)
        exact.upsert("wide", [VectorRecord(IDS[0], np.ones(4096, dtype=np.float32), {"user": {}})])
        assert ids_of(exact.search("wide", np.ones(4096, dtype=np.float32), 1)) == [IDS[0]]
    finally:
        exact.close()


@needs_pgvector
def test_pgvector_stores_share_collections_across_connections() -> None:
    first = make_pgvector_store("hnsw")
    second = make_pgvector_store("hnsw", schema=first.schema_name)
    try:
        first.create_collection("shared", 2, DistanceMetric.COSINE)
        second.create_collection("shared", 2, DistanceMetric.COSINE)
        first.upsert("shared", [VectorRecord(IDS[0], vec(1, 0), {"user": {}})])
        assert ids_of(second.search("shared", vec(1, 0), 1)) == [IDS[0]]
    finally:
        first.close()
        second.close()


# -- without a database -----------------------------------------------------------------------


def test_vector_literal_refuses_non_finite_values() -> None:
    assert vector_literal(vec(1, 0.5)) == "[1.0,0.5]"
    with pytest.raises(VectorStoreError, match="NaN or infinite"):
        vector_literal(vec(1, float("nan")))


def test_factory_needs_a_connection_string(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, vector_store={"provider": "pgvector"})
    with pytest.raises(ConfigurationError, match="RAG_ENGINE_POSTGRES_DSN"):
        build_vector_store(settings)
