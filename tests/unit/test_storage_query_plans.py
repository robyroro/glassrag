"""Document-level writes and reads must use per-document indexes, never scan the whole collection.

A statement that picks the per-collection index makes each document write cost grow with the
collection, which turns ingestion quadratic.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.engine import IngestionSource

PLANNED = ("SELECT", "DELETE", "UPDATE")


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
