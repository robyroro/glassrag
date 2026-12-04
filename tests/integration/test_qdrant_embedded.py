"""Qdrant adapter in embedded (local directory) mode. Requires only the qdrant-client package."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("qdrant_client")

from helpers import make_settings
from rag_engine import RAGEngine
from rag_engine.core.models import DistanceMetric
from rag_engine.core.protocols import VectorRecord
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.storage.sqlite import SQLiteStore
from rag_engine.storage.vectors import QdrantVectorStore

IDS = [f"6f1c2b9e-0000-5000-8000-00000000000{i}" for i in range(4)]


def vec(*values: float) -> np.ndarray:
    return np.array(values, dtype=np.float32)


def test_crud_filters_and_isolation(tmp_path: Path) -> None:
    store = QdrantVectorStore(path=tmp_path / "qdrant", prefix="t_")
    try:
        store.create_collection("a", 2, DistanceMetric.COSINE)
        store.create_collection("a", 2, DistanceMetric.COSINE)  # idempotent
        store.create_collection("b", 2, DistanceMetric.COSINE)
        store.upsert(
            "a",
            [
                VectorRecord(IDS[0], vec(1, 0), {"document_id": "d1", "user": {"lang": "en"}}),
                VectorRecord(IDS[1], vec(0, 1), {"document_id": "d2", "user": {"lang": "fr"}}),
            ],
        )
        store.upsert("b", [VectorRecord(IDS[2], vec(1, 0), {"document_id": "d3", "user": {}})])
        assert store.search("a", vec(1, 0.05), 5)[0][0] == IDS[0]
        assert [i for i, _ in store.search("a", vec(1, 0), 5, {"lang": "fr"})] == [IDS[1]]
        assert [i for i, _ in store.search("a", vec(1, 0), 5, {"document_id": ["d2"]})] == [IDS[1]]
        assert {i for i, _ in store.search("b", vec(1, 0), 5)} == {IDS[2]}
        store.delete("a", [IDS[0]])
        assert store.count("a") == 1 and store.count("b") == 1
        store.drop_collection("a")
        assert not store.collection_exists("a") and store.collection_exists("b")
    finally:
        store.close()


def test_engine_with_embedded_qdrant(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, vector_store={"provider": "qdrant"})
    store = SQLiteStore(settings.sqlite_path)
    vectors = QdrantVectorStore(path=settings.qdrant_path)
    with RAGEngine(settings, store=store, vectors=vectors, embedder=HashingEmbedder(256)) as rag:
        rag.create_collection("docs")
        item = rag.ingest_bytes("docs", b"Qdrant stores vectors for dense retrieval.", "q.txt")
        hits = rag.retrieve("dense vectors", "docs", mode="dense").hits
        assert hits and hits[0].chunk.metadata.document_id == item.document_id
        assert rag.verify_collection("docs")["consistent"]
        rag.delete_document("docs", item.document_id or "")
        assert rag.vectors.count("docs") == 0


def test_set_payload_replaces_and_skips_missing(tmp_path: Path) -> None:
    store = QdrantVectorStore(path=tmp_path / "qdrant", prefix="t_")
    try:
        store.create_collection("a", 2, DistanceMetric.COSINE)
        store.upsert(
            "a",
            [
                VectorRecord(IDS[0], vec(1, 0), {"document_id": "d1", "user": {"lang": "en"}}),
                VectorRecord(IDS[1], vec(0, 1), {"document_id": "d2", "user": {"lang": "en"}}),
            ],
        )
        store.set_payload("a", [IDS[0], IDS[3]], {"document_id": "d1", "user": {"tier": 2}})
        assert [i for i, _ in store.search("a", vec(1, 0), 5, {"tier": 2})] == [IDS[0]]
        assert [i for i, _ in store.search("a", vec(1, 0), 5, {"lang": "en"})] == [IDS[1]]
        assert store.count("a") == 2
        store.set_payload("a", [], {"user": {}})
    finally:
        store.close()


def test_engine_metadata_update_with_embedded_qdrant(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, vector_store={"provider": "qdrant"})
    store = SQLiteStore(settings.sqlite_path)
    vectors = QdrantVectorStore(path=settings.qdrant_path)
    with RAGEngine(settings, store=store, vectors=vectors, embedder=HashingEmbedder(256)) as rag:
        rag.create_collection("docs")
        item = rag.ingest_bytes(
            "docs", b"Qdrant stores vectors for dense retrieval.", "q.txt", metadata={"t": "a"}
        )
        rag.update_document_metadata("docs", item.document_id or "", set={"t": "b"})
        assert rag.retrieve("dense vectors", "docs", mode="dense", filters={"t": "b"}).hits
        assert not rag.retrieve("dense vectors", "docs", mode="dense", filters={"t": "a"}).hits


def test_access_filter(tmp_path: Path) -> None:
    store = QdrantVectorStore(path=tmp_path / "qdrant", prefix="t_")
    try:
        store.create_collection("a", 2, DistanceMetric.COSINE)
        store.upsert(
            "a",
            [
                VectorRecord(IDS[0], vec(1, 0), {"document_id": "d1", "user": {"lang": "en"}}),
                VectorRecord(IDS[1], vec(1, 0.1), {"document_id": "d2", "user": {}, "access": []}),
                VectorRecord(
                    IDS[2],
                    vec(1, 0.2),
                    {"document_id": "d3", "user": {"lang": "en"}, "access": ["legal"]},
                ),
                VectorRecord(
                    IDS[3], vec(1, 0.3), {"document_id": "d4", "user": {}, "access": ["hr", "x"]}
                ),
            ],
        )

        def found(**kwargs: object) -> list[str]:
            return [i for i, _ in store.search("a", vec(1, 0), 10, **kwargs)]  # type: ignore[arg-type]

        assert found() == IDS
        assert found(access_groups=frozenset()) == IDS[:2]
        assert found(access_groups=frozenset({"legal"})) == IDS[:3]
        assert found(access_groups=frozenset({"hr", "legal"})) == IDS
        assert found(access_groups=frozenset({"x"})) == [IDS[0], IDS[1], IDS[3]]
        assert found(filters={"lang": "en"}, access_groups=frozenset({"hr"})) == [IDS[0]]
        assert found(filters={"lang": "en"}, access_groups=frozenset({"legal"})) == [
            IDS[0],
            IDS[2],
        ]
    finally:
        store.close()
