"""Per-document access groups: the rules, the stores, and the engine in every retrieval mode."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from helpers import FakeGenerator, make_engine, open_second_store
from rag_engine import RAGEngine
from rag_engine.core.errors import AccessDeniedError, DocumentNotFoundError, InvalidInputError
from rag_engine.core.models import (
    DistanceMetric,
    Document,
    IngestionStatus,
    RetrievalMode,
    can_read,
    can_write,
    normalize_access_groups,
)
from rag_engine.core.protocols import VectorRecord
from rag_engine.storage.vectors import InMemoryVectorStore, payload_matches

LEGAL = frozenset({"legal"})
HR = frozenset({"hr"})
OUTSIDER = frozenset({"sales"})
TEXTS = {
    "public.md": b"# Holidays\n\nThe office closes for the winter holidays in December.",
    "legal.md": b"# Contracts\n\nThe winter holidays contract clause covers December closures.",
    "hr.md": b"# Salaries\n\nSalary reviews happen before the winter holidays in December.",
}
GROUPS: dict[str, list[str]] = {"public.md": [], "legal.md": ["legal"], "hr.md": ["hr"]}


# -- rules -------------------------------------------------------------------


def test_normalize_access_groups() -> None:
    assert normalize_access_groups(["b", "a", "b"]) == ("a", "b")
    assert normalize_access_groups([]) == ()
    for bad in (["-x"], [""], ["a b"], ["x" * 129], [1]):
        with pytest.raises(ValueError, match="invalid access group"):
            normalize_access_groups(bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not a string"):
        normalize_access_groups("legal")
    with pytest.raises(ValueError, match="at most 32"):
        normalize_access_groups([f"g{i}" for i in range(33)])


def test_read_and_write_rules() -> None:
    assert can_read((), LEGAL) and can_read(("legal", "hr"), LEGAL)
    assert not can_read(("hr",), LEGAL) and not can_read(("hr",), frozenset())
    assert can_read(("hr",), None) and can_write(("hr",), None) and can_write((), None)
    assert can_write(("legal",), LEGAL | HR)
    assert not can_write((), LEGAL), "a restricted caller does not own public documents"
    assert not can_write(("legal", "hr"), LEGAL), "shared with a group it is not in"


def test_document_validates_groups() -> None:
    assert Document.model_fields["access_groups"].default == ()


# -- vector payloads ------------------------------------------------------------


def test_payload_visibility() -> None:
    public = {"document_id": "d", "user": {"team": "x"}}
    legacy_empty = {"document_id": "d", "user": {}, "access": []}
    legal = {"document_id": "d", "user": {"team": "x"}, "access": ["legal"]}
    assert payload_matches(public, None, OUTSIDER) and payload_matches(legacy_empty, None, HR)
    assert payload_matches(legal, None, LEGAL | HR) and payload_matches(legal, None, None)
    assert not payload_matches(legal, None, HR) and not payload_matches(legal, None, frozenset())
    assert not payload_matches(legal, {"team": "y"}, LEGAL)
    assert payload_matches(legal, {"team": "x"}, LEGAL)


def test_memory_store_filters_by_access() -> None:
    store = InMemoryVectorStore()
    store.create_collection("c", 2, DistanceMetric.DOT)
    store.upsert(
        "c",
        [
            VectorRecord("a", np.array([1, 0], dtype=np.float32), {"document_id": "a"}),
            VectorRecord(
                "b", np.array([0.9, 0], dtype=np.float32), {"document_id": "b", "access": ["hr"]}
            ),
        ],
    )
    query = np.array([1, 0], dtype=np.float32)
    assert [i for i, _ in store.search("c", query, 5)] == ["a", "b"]
    assert [i for i, _ in store.search("c", query, 5, access_groups=LEGAL)] == ["a"]
    assert [i for i, _ in store.search("c", query, 5, access_groups=HR)] == ["a", "b"]
    assert [i for i, _ in store.search("c", query, 1, access_groups=LEGAL)] == ["a"]


# -- engine ------------------------------------------------------------------


@pytest.fixture
def rag(tmp_path: Path) -> Iterator[RAGEngine]:
    with make_engine(tmp_path, generator=FakeGenerator()) as engine:
        engine.create_collection("docs")
        for name, data in TEXTS.items():
            item = engine.ingest_bytes("docs", data, name, access_groups=GROUPS[name])
            assert item.status is IngestionStatus.INDEXED, item
        yield engine


def ids(rag: RAGEngine) -> dict[str, str]:
    return {d.source_key: d.id for d in rag.list_documents("docs")}


def sources(rag: RAGEngine, caller: frozenset[str] | None, mode: RetrievalMode) -> set[str]:
    result = rag.retrieve(
        "winter holidays December", "docs", mode=mode, top_k=10, access_groups=caller
    )
    documents = {d.id: d.source_key for d in rag.list_documents("docs")}
    return {documents[h.chunk.metadata.document_id] for h in result.hits}


@pytest.mark.parametrize("mode", [RetrievalMode.DENSE, RetrievalMode.SPARSE, RetrievalMode.HYBRID])
def test_retrieval_returns_only_visible_documents(rag: RAGEngine, mode: RetrievalMode) -> None:
    assert sources(rag, None, mode) == set(TEXTS)
    assert sources(rag, LEGAL, mode) == {"public.md", "legal.md"}
    assert sources(rag, HR, mode) == {"public.md", "hr.md"}
    assert sources(rag, OUTSIDER, mode) == {"public.md"}
    assert sources(rag, LEGAL | HR, mode) == set(TEXTS)


@pytest.mark.parametrize("mode", [RetrievalMode.DENSE, RetrievalMode.SPARSE, RetrievalMode.HYBRID])
def test_retrieval_combines_access_with_filters(rag: RAGEngine, mode: RetrievalMode) -> None:
    doc = ids(rag)
    result = rag.retrieve(
        "winter holidays",
        "docs",
        mode=mode,
        filters={"document_id": [doc["legal.md"], doc["hr.md"]]},
        access_groups=LEGAL,
    )
    assert {h.chunk.metadata.document_id for h in result.hits} == {doc["legal.md"]}


def test_stale_vector_payload_does_not_leak(rag: RAGEngine) -> None:
    """A payload left public by an interrupted change is caught by the metadata store check."""
    doc = ids(rag)["hr.md"]
    chunk_ids = rag.store.chunk_ids_by_document("docs", [doc])[doc]
    rag.vectors.set_payload("docs", chunk_ids, {"document_id": doc, "user": {}})
    assert "hr.md" not in sources(rag, LEGAL, RetrievalMode.DENSE)
    assert "hr.md" in sources(rag, HR, RetrievalMode.DENSE)


def test_query_context_holds_only_visible_documents(rag: RAGEngine) -> None:
    answer = rag.query("When are the winter holidays?", "docs", access_groups=OUTSIDER)
    visible = ids(rag)["public.md"]
    assert answer.retrieval.hits
    assert {h.chunk.metadata.document_id for h in answer.retrieval.hits} == {visible}
    assert {item.chunk.metadata.document_id for item in answer.context.items} == {visible}
    events = list(rag.stream_query("winter holidays?", "docs", access_groups=OUTSIDER))
    retrieval = events[0].data
    assert {h.chunk.metadata.document_id for h in retrieval.hits} == {visible}


def test_documents_listing_and_reads(rag: RAGEngine) -> None:
    doc = ids(rag)
    listed = [d.source_key for d in rag.list_documents("docs", access_groups=LEGAL)]
    assert listed == ["legal.md", "public.md"]
    assert [d.source_key for d in rag.list_documents("docs", access_groups=frozenset())] == [
        "public.md"
    ]
    assert [d.source_key for d in rag.list_documents("docs", query="md", access_groups=HR)] == [
        "hr.md",
        "public.md",
    ]
    assert rag.get_document("docs", doc["legal.md"], LEGAL).access_groups == ("legal",)
    with pytest.raises(DocumentNotFoundError):
        rag.get_document("docs", doc["legal.md"], HR)
    with pytest.raises(DocumentNotFoundError):
        rag.list_chunks("docs", doc["legal.md"], HR)
    assert rag.list_chunks("docs", doc["public.md"], HR)


def test_writes_need_ownership(rag: RAGEngine) -> None:
    doc = ids(rag)
    with pytest.raises(DocumentNotFoundError):
        rag.delete_document("docs", doc["legal.md"], HR)
    with pytest.raises(DocumentNotFoundError):
        rag.delete_document("docs", doc["public.md"], HR)
    report = rag.delete_documents("docs", [doc["legal.md"], doc["hr.md"], "nope"], HR)
    assert [d.document_id for d in report.deleted] == [doc["hr.md"]]
    assert set(report.missing) == {doc["legal.md"], "nope"}
    patch = rag.update_documents_metadata(
        "docs", [doc["legal.md"], doc["public.md"]], set={"x": 1}, caller_groups=LEGAL
    )
    assert [d.id for d in patch.updated] == [doc["legal.md"]]
    assert patch.missing == (doc["public.md"],)
    assert rag.get_document("docs", doc["legal.md"]).access_groups == ("legal",)
    with pytest.raises(DocumentNotFoundError):
        rag.update_document_metadata("docs", doc["public.md"], set={"x": 1}, caller_groups=LEGAL)


def test_set_access_groups(rag: RAGEngine) -> None:
    doc = ids(rag)
    report = rag.set_access_groups("docs", [doc["public.md"]], ["hr"])
    assert report.updated[0].access_groups == ("hr",)
    assert sources(rag, LEGAL, RetrievalMode.HYBRID) == {"legal.md"}
    # A restricted caller: only documents it owns, only to its own groups.
    with pytest.raises(AccessDeniedError):
        rag.set_access_groups("docs", [doc["legal.md"]], ["hr"], caller_groups=LEGAL)
    with pytest.raises(AccessDeniedError):
        rag.set_access_groups("docs", [doc["legal.md"]], [], caller_groups=LEGAL)
    report = rag.set_access_groups(
        "docs", [doc["legal.md"], doc["hr.md"]], ["legal"], caller_groups=LEGAL | {"other"}
    )
    assert [d.id for d in report.updated] == [doc["legal.md"]]
    assert report.missing == (doc["hr.md"],)
    with pytest.raises(InvalidInputError):
        rag.set_access_groups("docs", [doc["legal.md"]], ["bad group"])
    # Back to public: every caller sees it again, in both retrievers.
    rag.set_access_groups("docs", [doc["hr.md"], doc["public.md"]], [])
    assert sources(rag, OUTSIDER, RetrievalMode.DENSE) == {"public.md", "hr.md"}
    assert sources(rag, OUTSIDER, RetrievalMode.SPARSE) == {"public.md", "hr.md"}


def test_restricted_ingestion(rag: RAGEngine) -> None:
    caller = LEGAL | {"audit"}
    new = rag.ingest_bytes("docs", b"Audit notes for December.", "audit.md", caller_groups=caller)
    assert new.status is IngestionStatus.INDEXED
    assert rag.get_document("docs", new.document_id or "").access_groups == ("audit", "legal")
    chosen = rag.ingest_bytes(
        "docs", b"Only audit.", "a2.md", access_groups=["audit"], caller_groups=caller
    )
    assert rag.get_document("docs", chosen.document_id or "").access_groups == ("audit",)
    for groups in (["hr"], [], ["audit", "hr"]):
        refused = rag.ingest_bytes("docs", b"x", "x.md", access_groups=groups, caller_groups=caller)
        assert (refused.status, refused.error_code) == (IngestionStatus.FAILED, "forbidden")
    # Replacing a document it does not own is refused, whether it can see it or not.
    for name in ("hr.md", "public.md"):
        refused = rag.ingest_bytes("docs", b"new text", name, caller_groups=caller)
        assert (refused.status, refused.error_code) == (IngestionStatus.FAILED, "forbidden")
    assert rag.get_document("docs", ids(rag)["hr.md"]).version == 1
    # An owned document can be replaced; its groups stay unless new ones are given.
    replaced = rag.ingest_bytes("docs", b"Changed contract.", "legal.md", caller_groups=caller)
    assert replaced.status is IngestionStatus.UPDATED
    assert rag.get_document("docs", ids(rag)["legal.md"]).access_groups == ("legal",)


def test_duplicate_of_a_hidden_document_is_not_revealed(rag: RAGEngine) -> None:
    item = rag.ingest_bytes("docs", TEXTS["hr.md"], "copy.md", caller_groups=LEGAL)
    assert item.status is IngestionStatus.INDEXED and item.duplicate_of is None
    visible = rag.ingest_bytes("docs", TEXTS["public.md"], "copy2.md", caller_groups=LEGAL)
    assert visible.status is IngestionStatus.DUPLICATE
    assert visible.duplicate_of == ids(rag)["public.md"]


def test_unchanged_content_updates_groups_only_when_given(rag: RAGEngine) -> None:
    doc = ids(rag)["legal.md"]
    again = rag.ingest_bytes("docs", TEXTS["legal.md"], "legal.md")
    assert again.status is IngestionStatus.UNCHANGED
    assert rag.get_document("docs", doc).access_groups == ("legal",)
    regrouped = rag.ingest_bytes("docs", TEXTS["legal.md"], "legal.md", access_groups=["hr"])
    assert regrouped.status is IngestionStatus.UNCHANGED
    assert rag.get_document("docs", doc).access_groups == ("hr",)
    assert "legal.md" in sources(rag, HR, RetrievalMode.DENSE)


def test_access_groups_are_read_back_by_another_store(tmp_path: Path) -> None:
    with make_engine(tmp_path) as engine:
        engine.create_collection("docs")
        engine.ingest_bytes("docs", TEXTS["legal.md"], "legal.md", access_groups=["legal"])
        other = open_second_store(engine)
        try:
            (document,) = other.list_documents("docs")
            assert document.access_groups == ("legal",)
            assert other.list_documents("docs", access_groups=HR) == []
        finally:
            other.close()
