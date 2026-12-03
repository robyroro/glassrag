"""Engine: metadata updates without re-indexing, bulk deletes and document search."""

from __future__ import annotations

from typing import Any

import pytest

from rag_engine import RAGEngine
from rag_engine.core.errors import DocumentNotFoundError, InvalidInputError, VectorStoreError
from rag_engine.core.models import RetrievalMode

TEXTS = {
    "a.md": b"# Alpha\n\nRotating API keys every year keeps credentials fresh.",
    "b.md": b"# Beta\n\nRotating database passwords needs a maintenance window.",
    "c.md": b"# Gamma\n\nBackups are copied to cold storage each night.",
}


def ingest(engine: RAGEngine) -> dict[str, str]:
    ids: dict[str, str] = {}
    for name, data in TEXTS.items():
        item = engine.ingest_bytes("docs", data, name, metadata={"team": "ops"})
        ids[name] = item.document_id or ""
    return ids


def matching(engine: RAGEngine, mode: RetrievalMode, filters: dict[str, Any]) -> set[str]:
    hits = engine.retrieve("rotating keys backups", "docs", mode=mode, filters=filters).hits
    return {h.chunk.metadata.document_id for h in hits}


@pytest.mark.parametrize("mode", list(RetrievalMode))
def test_filters_see_new_metadata_in_every_mode(engine: RAGEngine, mode: RetrievalMode) -> None:
    ids = ingest(engine)
    report = engine.update_documents_metadata(
        "docs", [ids["a.md"], ids["b.md"]], set={"team": "dev", "level": 2}
    )
    assert [d.id for d in report.updated] == [ids["a.md"], ids["b.md"]]
    assert report.missing == ()
    assert matching(engine, mode, {"team": "dev"}) == {ids["a.md"], ids["b.md"]}
    assert matching(engine, mode, {"team": "ops"}) == {ids["c.md"]}
    assert matching(engine, mode, {"level": 2}) == {ids["a.md"], ids["b.md"]}


def test_update_one_document_merges_and_removes(engine: RAGEngine) -> None:
    ids = ingest(engine)
    before = engine.get_document("docs", ids["a.md"])
    document = engine.update_document_metadata(
        "docs", ids["a.md"], set={"owner": "kim", "draft": None}, remove=["team"]
    )
    assert document.metadata == {
        **{k: v for k, v in before.metadata.items() if k != "team"},
        "owner": "kim",
        "draft": None,
    }
    assert document.version == before.version
    assert document.updated_at > before.updated_at
    chunks = engine.list_chunks("docs", ids["a.md"])
    assert all(c.metadata.user == document.metadata for c in chunks)
    hits = engine.retrieve("rotating", "docs", mode="dense", filters={"owner": "kim"}).hits
    assert {h.chunk.metadata.document_id for h in hits} == {ids["a.md"]}


def test_unchanged_reingestion_keeps_edited_metadata(engine: RAGEngine) -> None:
    ids = ingest(engine)
    engine.update_document_metadata("docs", ids["a.md"], set={"team": "dev"})
    engine.ingest_bytes("docs", TEXTS["a.md"], "a.md", metadata={"team": "ops"})
    assert engine.get_document("docs", ids["a.md"]).metadata["team"] == "dev"


def test_lexical_index_is_not_rebuilt(engine: RAGEngine) -> None:
    ids = ingest(engine)
    engine.retrieve("rotating", "docs", mode="sparse")
    revision = engine.store.collection_revision("docs")
    engine.update_documents_metadata("docs", list(ids.values()), set={"x": 1})
    assert engine.store.collection_revision("docs") == revision


def test_missing_documents(engine: RAGEngine) -> None:
    ids = ingest(engine)
    report = engine.update_documents_metadata("docs", [ids["a.md"], "nope"], set={"x": 1})
    assert [d.id for d in report.updated] == [ids["a.md"]]
    assert report.missing == ("nope",)
    with pytest.raises(DocumentNotFoundError):
        engine.update_document_metadata("docs", "nope", set={"x": 1})


@pytest.mark.parametrize(
    ("to_set", "to_remove", "message"),
    [
        (None, None, "sets and removes nothing"),
        ({}, [], "sets and removes nothing"),
        ({"a": 1}, ["a"], "both set and removed: a"),
        ({"document_id": "x"}, None, "reserved metadata key"),
        ({"bad key": 1}, None, "invalid metadata key"),
        (None, ["bad key"], "invalid metadata key"),
        (None, "team", "list of keys"),
    ],
)
def test_invalid_patches(engine: RAGEngine, to_set: Any, to_remove: Any, message: str) -> None:
    ids = ingest(engine)
    with pytest.raises(InvalidInputError, match=message):
        engine.update_document_metadata("docs", ids["a.md"], set=to_set, remove=to_remove)


def test_bulk_id_limits(engine: RAGEngine) -> None:
    with pytest.raises(InvalidInputError, match="at least one"):
        engine.update_documents_metadata("docs", [], set={"x": 1})
    with pytest.raises(InvalidInputError, match="at most 500"):
        engine.delete_documents("docs", [f"d{i}" for i in range(501)])
    with pytest.raises(InvalidInputError, match="not a string"):
        engine.delete_documents("docs", "abc")


def test_sqlite_failure_restores_vector_payloads(
    engine: RAGEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = ingest(engine)

    def fail(*_: Any) -> list[str]:
        raise RuntimeError("disk full")

    monkeypatch.setattr(engine.store, "update_documents_metadata", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        engine.update_documents_metadata("docs", list(ids.values()), set={"team": "dev"})
    assert matching(engine, RetrievalMode.DENSE, {"team": "dev"}) == set()
    assert matching(engine, RetrievalMode.DENSE, {"team": "ops"}) == set(ids.values())
    assert engine.get_document("docs", ids["a.md"]).metadata["team"] == "ops"


def test_vector_failure_changes_nothing(engine: RAGEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = ingest(engine)
    original = engine.vectors.set_payload
    calls = {"n": 0}

    def flaky(collection: str, chunk_ids: Any, payload: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise VectorStoreError("memory", "down")
        original(collection, chunk_ids, payload)

    monkeypatch.setattr(engine.vectors, "set_payload", flaky)
    with pytest.raises(VectorStoreError):
        engine.update_documents_metadata("docs", list(ids.values()), set={"team": "dev"})
    monkeypatch.setattr(engine.vectors, "set_payload", original)
    assert matching(engine, RetrievalMode.DENSE, {"team": "dev"}) == set()
    assert all(engine.get_document("docs", i).metadata["team"] == "ops" for i in ids.values())


def test_bulk_delete(engine: RAGEngine) -> None:
    ids = ingest(engine)
    report = engine.delete_documents("docs", [ids["a.md"], ids["b.md"], ids["a.md"], "nope"])
    assert {d.document_id for d in report.deleted} == {ids["a.md"], ids["b.md"]}
    assert all(d.chunks_removed > 0 for d in report.deleted)
    assert report.missing == ("nope",)
    assert [d.id for d in engine.list_documents("docs")] == [ids["c.md"]]
    assert engine.verify_collection("docs")["consistent"]
    for mode in RetrievalMode:
        assert matching(engine, mode, {"team": "ops"}) <= {ids["c.md"]}


def test_list_documents_query(engine: RAGEngine) -> None:
    ids = ingest(engine)
    assert [d.id for d in engine.list_documents("docs", query="BETA")] == [ids["b.md"]]
    assert [d.id for d in engine.list_documents("docs", query="c.md")] == [ids["c.md"]]
    assert len(engine.list_documents("docs", query="")) == 3
