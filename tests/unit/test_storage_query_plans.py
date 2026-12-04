"""Document-level writes and reads must use per-document indexes, never scan the whole collection.

A statement that picks the per-collection index makes each document write cost grow with the
collection, which turns ingestion quadratic.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from helpers import TEST_STORE, make_engine
from rag_engine import RAGEngine
from rag_engine.core.errors import CollectionNotFoundError
from rag_engine.engine import IngestionSource

PLANNED = ("SELECT", "DELETE", "UPDATE")
pytestmark = pytest.mark.skipif(TEST_STORE != "sqlite", reason="SQLite query plans")


def traced_plans(conn: sqlite3.Connection, action: Callable[[], object]) -> dict[str, list[str]]:
    """Run ``action`` and return the query plan of every statement it executed."""
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        action()
    finally:
        conn.set_trace_callback(None)
    return {
        sql: [row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]
        for sql in dict.fromkeys(statements)
        if sql.lstrip().upper().startswith(PLANNED)
    }


def assert_document_scoped(plans: dict[str, list[str]]) -> None:
    assert plans, "no statements were traced"
    for sql, plan in plans.items():
        for step in plan:
            assert "chunks_collection" not in step, f"{sql!r} scans the collection: {plan}"
            assert not step.startswith("SCAN"), f"{sql!r} scans a table: {plan}"


def source(key: str, text: str) -> IngestionSource:
    return IngestionSource(data=text.encode(), filename=f"{key}.txt", source_key=key)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[RAGEngine]:
    rag = make_engine(tmp_path)
    rag.create_collection("docs")
    rag.ingest_sources(
        "docs", [source(f"doc{i}", f"document {i} about topic {i}") for i in range(5)]
    )
    yield rag
    rag.close()


def test_replacing_a_document_does_not_scan_the_collection(engine: RAGEngine) -> None:
    store = engine.store
    document = store.list_documents("docs")[0]
    chunks = store.list_chunks("docs", document.id)
    new_version = document.model_copy(update={"version": document.version + 1})
    plans = traced_plans(
        store._conn,
        lambda: store.replace_document(new_version, chunks, [{"replaced": 1}] * len(chunks)),
    )
    assert_document_scoped(plans)


def test_deleting_a_document_does_not_scan_the_collection(engine: RAGEngine) -> None:
    document_id = engine.list_documents("docs")[0].id
    plans = traced_plans(
        engine.store._conn, lambda: engine.store.delete_document("docs", document_id)
    )
    assert_document_scoped(plans)


def test_listing_a_documents_chunks_does_not_scan_the_collection(engine: RAGEngine) -> None:
    document_id = engine.list_documents("docs")[0].id
    plans = traced_plans(engine.store._conn, lambda: engine.store.list_chunks("docs", document_id))
    assert_document_scoped(plans)


# The per-collection chunk count in get_collection(); internal paths must not run it.
COUNTING = "FROM chunks k WHERE k.collection"


def traced_statements(conn: sqlite3.Connection, action: Callable[[], object]) -> list[str]:
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        action()
    finally:
        conn.set_trace_callback(None)
    return statements


def assert_not_counted(statements: list[str]) -> None:
    assert statements, "no statements were traced"
    counted = [sql for sql in statements if COUNTING in sql]
    assert not counted, f"collection rows were counted: {counted}"


def test_retrieval_does_not_count_the_collection(engine: RAGEngine) -> None:
    statements = traced_statements(engine.store._conn, lambda: engine.retrieve("topic 3", "docs"))
    assert_not_counted(statements)


def test_ingestion_does_not_count_the_collection(engine: RAGEngine) -> None:
    statements = traced_statements(
        engine.store._conn,
        lambda: engine.ingest_sources("docs", [source("doc9", "a new document about topic 9")]),
    )
    assert_not_counted(statements)


def test_document_reads_and_deletes_do_not_count_the_collection(engine: RAGEngine) -> None:
    document_id = engine.store.list_documents("docs")[0].id
    statements = traced_statements(
        engine.store._conn,
        lambda: (
            engine.list_documents("docs"),
            engine.get_document("docs", document_id),
            engine.list_chunks("docs", document_id),
            engine.delete_document("docs", document_id),
        ),
    )
    assert_not_counted(statements)


def test_get_collection_counts_only_when_asked(engine: RAGEngine) -> None:
    counted = engine.store.get_collection("docs")
    assert (counted.document_count, counted.chunk_count >= 5) == (5, True)
    bare = engine.store.get_collection("docs", with_counts=False)
    assert (bare.document_count, bare.chunk_count) == (0, 0)
    assert bare.dimension == counted.dimension == 256


def test_require_collection(engine: RAGEngine) -> None:
    engine.require_collection("docs")
    with pytest.raises(CollectionNotFoundError):
        engine.require_collection("missing")
