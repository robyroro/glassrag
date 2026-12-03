"""SQLite store: metadata updates, bulk deletes, document search."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rag_engine.core.models import (
    ChunkMetadata,
    CollectionInfo,
    DistanceMetric,
    Document,
    DocumentChunk,
    SourceLocation,
    utc_now,
)
from rag_engine.storage.sqlite import SQLiteStore


def _document(collection: str, doc_id: str, title: str, key: str, metadata: dict) -> Document:
    now = utc_now()
    return Document(
        id=doc_id,
        collection=collection,
        source_key=key,
        title=title,
        mime_type="text/plain",
        fingerprint=f"fp-{doc_id}",
        version=1,
        size_bytes=10,
        chunk_count=2,
        metadata=metadata,
        created_at=now,
        updated_at=now,
    )


def _chunks(document: Document) -> list[DocumentChunk]:
    return [
        DocumentChunk(
            id=f"{document.id}-c{i}",
            collection=document.collection,
            text=f"text {i}",
            metadata=ChunkMetadata(
                document_id=document.id,
                document_title=document.title,
                document_version=1,
                ordinal=i,
                mime_type="text/plain",
                token_count=2,
                strategy="fixed",
                location=SourceLocation(char_start=0, char_end=6),
                user=dict(document.metadata),
            ),
        )
        for i in range(2)
    ]


@pytest.fixture
def store(tmp_path: Path) -> SQLiteStore:
    s = SQLiteStore(tmp_path / "m.sqlite3")
    for name in ("docs", "other"):
        s.create_collection(
            CollectionInfo(
                name=name,
                embedding_provider="hashing",
                embedding_model="h",
                dimension=4,
                metric=DistanceMetric.COSINE,
                created_at=utc_now(),
            )
        )
    rows = [
        ("docs", "d1", "Install guide", "guides/install.md", {"team": "ops"}),
        ("docs", "d2", "100% uptime_notes", "notes/up.txt", {"team": "ops", "draft": True}),
        ("docs", "d3", "Changelog", "CHANGES.md", {}),
        ("other", "o1", "Install guide", "install.md", {"team": "ops"}),
    ]
    for collection, doc_id, title, key, metadata in rows:
        document = _document(collection, doc_id, title, key, metadata)
        chunks = _chunks(document)
        s.replace_document(document, chunks, [Counter({"text": 1})] * len(chunks))
    return s


def test_search_matches_title_or_source_key_case_insensitively(store: SQLiteStore) -> None:
    assert [d.id for d in store.list_documents("docs", query="INSTALL")] == ["d1"]
    assert [d.id for d in store.list_documents("docs", query="changes")] == ["d3"]
    assert [d.id for d in store.list_documents("docs", query="guide", limit=1, offset=1)] == []


def test_search_escapes_like_wildcards(store: SQLiteStore) -> None:
    assert [d.id for d in store.list_documents("docs", query="100%")] == ["d2"]
    assert [d.id for d in store.list_documents("docs", query="%")] == ["d2"]
    assert [d.id for d in store.list_documents("docs", query="_")] == ["d2"]
    assert store.list_documents("docs", query="\\") == []


def test_metadata_update_writes_documents_and_chunks(store: SQLiteStore) -> None:
    when = datetime(2026, 12, 3, tzinfo=UTC)
    found = store.update_documents_metadata(
        "docs", {"d1": {"team": "dev", "n": 3}, "o1": {"x": 1}, "zz": {}}, when
    )
    assert found == ["d1"]
    document = store.get_document("docs", "d1")
    assert document.metadata == {"team": "dev", "n": 3}
    assert document.updated_at == when
    assert document.version == 1
    assert all(c.metadata.user == {"team": "dev", "n": 3} for c in store.list_chunks("docs", "d1"))
    assert store.filtered_chunk_ids("docs", {"team": "dev"}) == ["d1-c0", "d1-c1"]
    assert store.filtered_chunk_ids("docs", {"n": 3}) == ["d1-c0", "d1-c1"]
    # Another collection's document with an ID passed here is untouched.
    assert store.get_document("other", "o1").metadata == {"team": "ops"}


def test_metadata_update_keeps_the_revision(store: SQLiteStore) -> None:
    before = store.collection_revision("docs")
    store.update_documents_metadata("docs", {"d1": {}}, utc_now())
    assert store.collection_revision("docs") == before


def test_metadata_update_rejects_bad_keys(store: SQLiteStore) -> None:
    with pytest.raises(ValueError, match="invalid metadata key"):
        store.update_documents_metadata("docs", {"d1": {"bad key": 1}}, utc_now())
    assert store.get_document("docs", "d1").metadata == {"team": "ops"}


def test_bulk_delete(store: SQLiteStore) -> None:
    before = store.collection_revision("docs")
    deleted = store.delete_documents("docs", ["d1", "d2", "d1", "o1", "missing"])
    assert deleted == {"d1": ["d1-c0", "d1-c1"], "d2": ["d2-c0", "d2-c1"]}
    assert [d.id for d in store.list_documents("docs")] == ["d3"]
    assert store.collection_revision("docs") == before + 1
    assert store.get_document("other", "o1")
    assert sorted(store.postings("docs", ["text"])) == [
        ("d3-c0", "text", 1, 1),
        ("d3-c1", "text", 1, 1),
    ]


def test_bulk_delete_of_nothing_keeps_the_revision(store: SQLiteStore) -> None:
    before = store.collection_revision("docs")
    assert store.delete_documents("docs", ["missing"]) == {}
    assert store.collection_revision("docs") == before


def test_lookups_by_ids(store: SQLiteStore) -> None:
    assert set(store.documents_by_ids("docs", ["d1", "o1", "d3"])) == {"d1", "d3"}
    assert store.chunk_ids_by_document("docs", ["d1", "o1"]) == {
        "d1": ["d1-c0", "d1-c1"],
        "o1": [],
    }


def test_chunk_metadata_json_keeps_other_fields(store: SQLiteStore) -> None:
    store.update_documents_metadata("docs", {"d1": {"a": None}}, utc_now())
    raw = store._query("SELECT metadata, user_metadata FROM chunks WHERE id = 'd1-c0'")[0]
    assert json.loads(raw[1]) == {"a": None}
    meta = json.loads(raw[0])
    assert meta["user"] == {"a": None} and meta["document_title"] == "Install guide"
