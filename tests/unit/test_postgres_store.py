"""PostgreSQL metadata store: the same calls return the same results as the SQLite store.

Runs when ``RAG_ENGINE_TEST_POSTGRES_DSN`` names a database the tests may create schemas in (see
``tests/helpers.py``); skipped otherwise, except the configuration tests.
"""

from __future__ import annotations

import threading
import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from helpers import (
    TEST_POSTGRES_DSN,
    make_postgres_store,
    make_settings,
    new_postgres_schema,
)
from rag_engine.core.errors import (
    CollectionNotFoundError,
    ConfigurationError,
    ConflictError,
    DocumentNotFoundError,
    EvaluationBusyError,
)
from rag_engine.core.models import (
    ChunkMetadata,
    CollectionInfo,
    DistanceMetric,
    Document,
    DocumentChunk,
    Metadata,
    SourceLocation,
    utc_now,
)
from rag_engine.factory import build_metadata_store, describe_metadata_store
from rag_engine.storage import postgres, sqlite
from rag_engine.storage.metadata import MetadataStore, PostgresStore, SQLiteStore

needs_postgres = pytest.mark.skipif(
    TEST_POSTGRES_DSN is None, reason="set RAG_ENGINE_TEST_POSTGRES_DSN to run"
)

CREATED = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
WORDS = ["alpha", "beta", "gamma", "delta", "Émile", "zeta", "eta", "theta", "_x", "a%b"]


def info(name: str) -> CollectionInfo:
    return CollectionInfo(
        name=name,
        embedding_provider="hashing",
        embedding_model="h",
        dimension=4,
        metric=DistanceMetric.COSINE,
        created_at=CREATED,
    )


def document(
    collection: str, doc_id: str, title: str, key: str, metadata: Metadata, chunks: int
) -> Document:
    now = CREATED
    return Document(
        id=doc_id,
        collection=collection,
        source_key=key,
        title=title,
        mime_type="text/plain",
        fingerprint=f"fp-{doc_id[:4]}",
        version=1,
        size_bytes=10,
        chunk_count=chunks,
        metadata=metadata,
        created_at=now,
        updated_at=now,
    )


def chunks_of(
    doc: Document, rng: np.random.Generator
) -> tuple[list[DocumentChunk], list[Counter[str]]]:
    chunks: list[DocumentChunk] = []
    tfs: list[Counter[str]] = []
    for i in range(doc.chunk_count):
        words = list(rng.choice(WORDS, size=int(rng.integers(1, 12))))
        text = " ".join(words) + "\tline\nnext \\ end"
        chunks.append(
            DocumentChunk(
                id=str(uuid.UUID(int=int(rng.integers(0, 2**62)))),
                collection=doc.collection,
                text=text,
                metadata=ChunkMetadata(
                    document_id=doc.id,
                    document_title=doc.title,
                    document_version=1,
                    ordinal=i,
                    mime_type="text/plain",
                    token_count=len(words),
                    strategy="fixed",
                    location=SourceLocation(char_start=0, char_end=len(text)),
                    user=dict(doc.metadata),
                ),
            )
        )
        tfs.append(Counter(words))
    return chunks, tfs


DOCUMENTS: list[tuple[str, str, str, str, Metadata, int]] = [
    ("docs", "d1", "Install guide", "guides/install.md", {"team": "ops", "year": 2024}, 3),
    ("docs", "d2", "100% uptime_notes", "notes/up.txt", {"team": "ops", "draft": True}, 2),
    ("docs", "d3", "Changelog", "CHANGES.md", {"year": 2025, "score": 0.5}, 4),
    ("docs", "d4", "Émile's NOTES", "émile/notes.md", {"team": "dev", "year": 2025}, 1),
    ("docs", "d5", "Empty", "empty.md", {}, 0),
    ("other", "o1", "Install guide", "install.md", {"team": "ops"}, 2),
]


def fill(store: MetadataStore) -> None:
    rng = np.random.default_rng(7)
    store.create_collection(info("docs"))
    store.create_collection(info("other"))
    for row in DOCUMENTS:
        doc = document(*row)
        chunks, tfs = chunks_of(doc, rng)
        store.replace_document(doc, chunks, tfs)


@pytest.fixture
def pair(tmp_path: Path) -> Iterator[tuple[SQLiteStore, PostgresStore]]:
    if TEST_POSTGRES_DSN is None:
        pytest.skip("set RAG_ENGINE_TEST_POSTGRES_DSN to run")
    lite = SQLiteStore(tmp_path / "m.sqlite3")
    pg = make_postgres_store()
    yield lite, pg
    lite.close()
    pg.close()


def same(pair: tuple[SQLiteStore, PostgresStore], method: str, *args: Any, **kwargs: Any) -> Any:
    lite, pg = pair
    expected = getattr(lite, method)(*args, **kwargs)
    actual = getattr(pg, method)(*args, **kwargs)
    assert actual == expected, method
    return expected


def snapshots_equal(a: sqlite.LexicalSnapshot, b: sqlite.LexicalSnapshot) -> None:
    for field in fields(a):
        left, right = getattr(a, field.name), getattr(b, field.name)
        if isinstance(left, np.ndarray):
            assert left.dtype == right.dtype, field.name
            assert np.array_equal(left, right), field.name
        else:
            assert left == right, field.name


@needs_postgres
def test_documents_and_chunks_match_sqlite(pair: tuple[SQLiteStore, PostgresStore]) -> None:
    for store in pair:
        fill(store)
    assert pair[1].schema_version == pair[0].schema_version == len(postgres.MIGRATIONS)
    same(pair, "list_collections")
    same(pair, "get_collection", "docs")
    same(pair, "get_collection", "docs", with_counts=False)
    assert same(pair, "collection_exists", "nope") is False
    same(pair, "count_documents", "docs")
    for query in (None, "install", "INSTALL", "%", "_", "100%", "notes", "\\"):
        same(pair, "list_documents", "docs", 100, 0, query)
    same(pair, "list_documents", "docs", 2, 1)
    same(pair, "documents_by_ids", "docs", ["d1", "d3", "o1", "missing", "d1"])
    same(pair, "find_document_by_source", "docs", "CHANGES.md")
    same(pair, "find_document_by_fingerprint", "docs", "fp-d1", exclude_source_key="x")
    same(
        pair,
        "find_document_by_fingerprint",
        "docs",
        "fp-d1",
        exclude_source_key="guides/install.md",
    )
    by_doc = same(pair, "chunk_ids_by_document", "docs", ["d1", "d5", "o1", "d3"])
    ids = by_doc["d1"] + by_doc["d3"]
    same(pair, "get_chunks", "docs", [*ids, "missing"])
    same(pair, "list_chunks", "docs", "d3")
    assert sorted(pair[0].chunk_ids("docs")) == sorted(pair[1].chunk_ids("docs"))
    with pytest.raises(DocumentNotFoundError):
        pair[1].get_document("docs", "o1")
    with pytest.raises(CollectionNotFoundError):
        pair[1].get_collection("nope")
    with pytest.raises(ConflictError):
        pair[1].create_collection(info("docs"))


@needs_postgres
def test_lexical_index_matches_sqlite(pair: tuple[SQLiteStore, PostgresStore]) -> None:
    for store in pair:
        fill(store)
    lite, pg = pair
    snapshots_equal(lite.lexical_snapshot("docs"), pg.lexical_snapshot("docs"))
    snapshots_equal(lite.lexical_snapshot("missing"), pg.lexical_snapshot("missing"))
    same(pair, "collection_revision", "docs")
    lexical_count, lexical_avg = lite.lexical_stats("docs")
    assert pg.lexical_stats("docs") == (lexical_count, pytest.approx(lexical_avg))
    same(pair, "document_frequencies", "docs", ["alpha", "Émile", "a%b", "none"])
    same(pair, "document_frequencies", "docs", [])
    filters: list[dict[str, Any]] = [
        {"team": "ops"},
        {"team": ["ops", "dev"]},
        {"year": 2025},
        {"year": [2024, 2025]},
        {"draft": True},
        {"score": 0.5},
        {"team": "ops", "year": 2024},
        {"document_id": "d3"},
        {"document_id": ["d1", "d4"]},
        {"team": []},
        {"missing": "x"},
    ]
    for f in filters:
        assert sorted(lite.filtered_chunk_ids("docs", f)) == sorted(
            pg.filtered_chunk_ids("docs", f)
        ), f
        terms = ["alpha", "beta", "Émile"]
        assert sorted(lite.postings("docs", terms, f)) == sorted(pg.postings("docs", terms, f)), f
    assert sorted(lite.postings("docs", ["alpha"])) == sorted(pg.postings("docs", ["alpha"]))
    assert pg.postings("docs", []) == []


@needs_postgres
def test_updates_and_deletes_match_sqlite(pair: tuple[SQLiteStore, PostgresStore]) -> None:
    for store in pair:
        fill(store)
    when = utc_now()
    same(pair, "update_documents_metadata", "docs", {"d1": {"team": "new"}, "zz": {}}, when)
    same(pair, "get_document", "docs", "d1")
    ids = pair[0].chunk_ids_by_document("docs", ["d1"])["d1"]
    same(pair, "get_chunks", "docs", ids)
    assert pair[1].filtered_chunk_ids("docs", {"team": "new"})
    same(pair, "collection_revision", "docs")
    same(pair, "delete_documents", "docs", ["d2", "missing", "d2"])
    same(pair, "delete_document", "docs", "d3")
    with pytest.raises(DocumentNotFoundError):
        pair[1].delete_document("docs", "d3")
    same(pair, "collection_revision", "docs")
    snapshots_equal(pair[0].lexical_snapshot("docs"), pair[1].lexical_snapshot("docs"))
    # Replacing a document returns the chunk IDs of the old version that are gone.
    rng = np.random.default_rng(3)
    doc = document(*DOCUMENTS[0])
    chunks, tfs = chunks_of(doc, rng)
    same(pair, "replace_document", doc, chunks, tfs)
    same(pair, "list_chunks", "docs", "d1")
    same(pair, "delete_collection", "other")
    for store in pair:
        with pytest.raises(CollectionNotFoundError):
            store.delete_collection("other")
    same(pair, "list_collections")
    same(pair, "collection_revision", "other")


@needs_postgres
def test_jobs_and_evaluations_match_sqlite(pair: tuple[SQLiteStore, PostgresStore]) -> None:
    for store in pair:
        store.create_collection(info("docs"))
    now = "2026-12-01T10:00:00+00:00"
    items = [{"id": "q1", "question": "Ce înseamnă „RAG”?", "relevant": {"a.md": 1}}]
    for store in pair:
        store.save_job("j1", "docs", "running", 2, 1, [{"name": "a"}])
        store.save_job("j1", "docs", "done", 2, 2, [{"name": "a"}, {"name": "b"}])
        for i in range(3):
            store.create_eval_set(
                {
                    "id": f"s{i}",
                    "collection": "docs",
                    "name": f"set {i}",
                    "description": None,
                    "items": items,
                    "created_at": now,
                }
            )
    for key in ("created_at", "updated_at"):
        assert pair[0].get_job("j1")[key] <= pair[1].get_job("j1")[key]  # type: ignore[index]
    lite_job, pg_job = pair[0].get_job("j1"), pair[1].get_job("j1")
    assert lite_job and pg_job
    assert {k: v for k, v in lite_job.items() if not k.endswith("_at")} == {
        k: v for k, v in pg_job.items() if not k.endswith("_at")
    }
    same(pair, "get_job", "missing")
    with pytest.raises(ConflictError):
        pair[1].create_eval_set(
            {
                "id": "x",
                "collection": "docs",
                "name": "set 0",
                "description": None,
                "items": items,
                "created_at": now,
            }
        )
    with pytest.raises(CollectionNotFoundError):
        pair[1].create_eval_set(
            {
                "id": "y",
                "collection": "nope",
                "name": "n",
                "description": None,
                "items": items,
                "created_at": now,
            }
        )
    same(pair, "list_eval_sets", "docs", 10, 0)
    same(pair, "list_eval_sets", "docs", 1, 1)
    same(pair, "get_eval_set", "docs", "s1")
    same(pair, "get_eval_set", "docs", "s1", with_items=False)
    for i, set_id in enumerate(("s0", "s0", "s1")):
        run = {
            "id": f"r{i}",
            "set_id": set_id,
            "collection": "docs",
            "params": {"k": [1]},
            "total": 3,
            "created_at": now,
        }
        same(pair, "create_eval_run", run)
        with pytest.raises(EvaluationBusyError):
            pair[1].create_eval_run({**run, "id": "busy"})
        assert same(pair, "unfinished_eval_runs") == [f"r{i}"]
        assert same(pair, "start_eval_run", f"r{i}", {"chunks": 1}, now) is True
        same(pair, "start_eval_run", f"r{i}", {"chunks": 1}, now)
        for position in range(3):
            same(
                pair,
                "add_eval_result",
                f"r{i}",
                position,
                f"q{position}",
                {"position": position, "text": "ă"},
                errors=0,
            )
        same(pair, "finish_eval_run", f"r{i}", "succeeded", {"ndcg": 0.5}, None, now)
        same(pair, "add_eval_result", f"r{i}", 3, "q3", {}, errors=0)
        same(pair, "finish_eval_run", f"r{i}", "failed", {}, {"message": "late"}, now)
    same(pair, "list_eval_runs", "s0", 10, 0)
    same(pair, "latest_eval_runs", ["s0", "s1", "s2"])
    same(pair, "latest_eval_runs", [])
    same(pair, "get_eval_run", "r1", "docs")
    same(pair, "get_eval_run", "r1", "other")
    same(pair, "list_eval_results", "r1")
    same(pair, "list_eval_results", "r1", 1, 1)
    same(pair, "list_eval_results", "r1", None, 2)
    same(pair, "count_eval_results", "r1")
    same(pair, "delete_eval_run", "r1", "docs")
    same(pair, "delete_eval_run", "r1", "docs")
    same(pair, "delete_eval_set", "docs", "s1")
    same(pair, "list_eval_sets", "docs", 10, 0)
    same(pair, "unfinished_eval_runs")


@needs_postgres
def test_filters_compare_json_types_strictly() -> None:
    """``true`` matches only JSON true (SQLite's json_extract also matches the number 1)."""
    store = make_postgres_store()
    try:
        store.create_collection(info("docs"))
        rng = np.random.default_rng(1)
        for doc_id, flag in (("a", True), ("b", 1), ("c", "true")):
            doc = document("docs", doc_id, doc_id, doc_id, {"flag": flag}, 1)
            store.replace_document(doc, *chunks_of(doc, rng))
        by_doc = store.chunk_ids_by_document("docs", ["a", "b", "c"])
        assert store.filtered_chunk_ids("docs", {"flag": True}) == by_doc["a"]
        assert store.filtered_chunk_ids("docs", {"flag": 1}) == by_doc["b"]
        assert store.filtered_chunk_ids("docs", {"flag": "true"}) == by_doc["c"]
    finally:
        store.close()


@needs_postgres
def test_a_second_connection_sees_the_same_schema_and_writers_are_serialized() -> None:
    schema = new_postgres_schema()
    first = make_postgres_store(schema)
    second = make_postgres_store(schema)  # another process: migrations are not applied twice
    try:
        assert first.schema_version == second.schema_version == len(postgres.MIGRATIONS)
        first.create_collection(info("docs"))
        doc = document("docs", "d1", "Doc", "doc.md", {}, 3)
        errors: list[BaseException] = []

        def replace(store: PostgresStore, seed: int) -> None:
            rng = np.random.default_rng(seed)
            try:
                for _ in range(10):
                    store.replace_document(doc, *chunks_of(doc, rng))
            except BaseException as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [
            threading.Thread(target=replace, args=(store, seed))
            for seed, store in enumerate((first, second))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert second.collection_revision("docs") == 20
        snapshot = first.lexical_snapshot("docs")
        assert len(snapshot.chunk_ids) == 3
        assert snapshot.revision == 20
    finally:
        first.close()
        second.close()


@needs_postgres
def test_startup_recovery_leaves_runs_of_live_processes_alone(tmp_path: Path) -> None:
    from rag_engine import RAGEngine
    from rag_engine.embeddings.providers import HashingEmbedder
    from rag_engine.evaluation.live import LiveEvaluator
    from rag_engine.storage.vectors import InMemoryVectorStore

    schema = new_postgres_schema()
    owner = make_postgres_store(schema)
    owner.create_collection(info("docs"))
    items = [{"id": "q1", "question": "q", "relevant": {"a.md": 1}}]
    owner.create_eval_set(
        {
            "id": "s1",
            "collection": "docs",
            "name": "n",
            "description": None,
            "items": items,
            "created_at": "2026-12-01T10:00:00+00:00",
        }
    )
    run = {
        "id": "r1",
        "set_id": "s1",
        "collection": "docs",
        "params": {},
        "total": 1,
        "created_at": "2026-12-01T10:00:00+00:00",
    }
    owner.create_eval_run(run)
    with RAGEngine(
        make_settings(tmp_path),
        store=make_postgres_store(schema),
        vectors=InMemoryVectorStore(),
        embedder=HashingEmbedder(256),
    ) as starting:
        evaluator = LiveEvaluator(starting)
        assert evaluator.recover() == 0  # the owner is alive
        assert starting.store.get_eval_run("r1")["status"] == "queued"  # type: ignore[index]
        owner.close()  # the owner exits without finishing the run
        assert evaluator.recover() == 1
        assert starting.store.get_eval_run("r1")["status"] == "interrupted"  # type: ignore[index]


@needs_postgres
def test_engine_end_to_end_on_postgres(tmp_path: Path) -> None:
    from rag_engine.core.models import RetrievalMode, RetrievalRequest

    settings = make_settings(tmp_path)
    from rag_engine import RAGEngine
    from rag_engine.embeddings.providers import HashingEmbedder
    from rag_engine.storage.vectors import InMemoryVectorStore

    with RAGEngine(
        settings,
        store=make_postgres_store(),
        vectors=InMemoryVectorStore(),
        embedder=HashingEmbedder(256),
    ) as rag:
        rag.create_collection("docs")
        source = tmp_path / "note.md"
        source.write_text("# Ports\n\nThe server listens on port 8080 by default.\n", "utf-8")
        rag.ingest_path("docs", source)
        result = rag.retrieve(
            RetrievalRequest(collection="docs", query="which port", mode=RetrievalMode.SPARSE)
        )
        assert result.hits
        assert "8080" in result.hits[0].chunk.text


def test_the_factory_builds_sqlite_by_default(tmp_path: Path) -> None:
    store = build_metadata_store(make_settings(tmp_path))
    try:
        assert isinstance(store, SQLiteStore)
        assert describe_metadata_store(store) == "SQLite"
    finally:
        store.close()


def test_postgres_needs_a_connection_string(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, metadata_store={"provider": "postgres"})
    with pytest.raises(ConfigurationError, match="RAG_ENGINE_POSTGRES_DSN"):
        build_metadata_store(settings)


def test_an_unreachable_server_is_a_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("psycopg")
    monkeypatch.setenv("PG_TEST_DSN", "postgresql://nobody@127.0.0.1:1/none")
    settings = make_settings(
        tmp_path,
        metadata_store={"provider": "postgres", "dsn_env": "PG_TEST_DSN", "connect_timeout_s": 2},
    )
    with pytest.raises(ConfigurationError, match="cannot connect to PostgreSQL"):
        build_metadata_store(settings)


def test_schema_names_are_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="schema_name"):
        make_settings(tmp_path, metadata_store={"schema_name": "Bad-Name"})


@needs_postgres
def test_access_groups_match_sqlite(pair: tuple[SQLiteStore, PostgresStore]) -> None:
    for store in pair:
        fill(store)
    when = utc_now()
    found = same(
        pair,
        "set_access_groups",
        "docs",
        {"d1": ["legal"], "d2": ["legal", "hr"], "d4": ["hr"], "o1": ["hr"], "zz": ["x"]},
        when,
    )
    assert found == ["d1", "d2", "d4"]
    same(pair, "get_document", "docs", "d2")
    callers: list[frozenset[str] | None] = [
        None,
        frozenset(),
        frozenset({"legal"}),
        frozenset({"hr"}),
        frozenset({"hr", "legal"}),
        frozenset({"nobody"}),
        frozenset({"a'b", 'c"d'}),
    ]
    for caller in callers:
        for query in (None, "notes", "install"):
            same(pair, "list_documents", "docs", 100, 0, query, caller)
        for filters in (None, {"team": "ops"}, {"year": [2024, 2025]}):
            assert sorted(pair[0].filtered_chunk_ids("docs", filters, caller)) == sorted(
                pair[1].filtered_chunk_ids("docs", filters, caller)
            ), (filters, caller)
    visible = {d.id for d in pair[1].list_documents("docs", access_groups=frozenset({"legal"}))}
    assert visible == {"d1", "d2", "d3", "d5"}
    same(pair, "set_access_groups", "docs", {"d2": []}, when)
    assert pair[1].get_document("docs", "d2").access_groups == ()
    # Reopening reads the groups back.
    pg_schema_store = pair[1]
    assert pg_schema_store.documents_by_ids("docs", ["d1"])["d1"].access_groups == ("legal",)
