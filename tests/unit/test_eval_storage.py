"""SQLite storage of evaluation sets, runs and results."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.core.errors import CollectionNotFoundError, ConflictError, EvaluationBusyError
from rag_engine.storage.sqlite import MIGRATIONS, SQLiteStore

NOW = "2026-12-01T10:00:00+00:00"


def eval_set(set_id: str = "s1", name: str = "smoke") -> dict[str, Any]:
    return {
        "id": set_id,
        "collection": "docs",
        "name": name,
        "description": None,
        "items": [
            {
                "id": "q1",
                "question": "x",
                "relevant": {"a.md": 1},
                "answers": [],
                "answerable": True,
            }
        ],
        "created_at": NOW,
    }


def run(run_id: str = "r1", set_id: str = "s1") -> dict[str, Any]:
    return {
        "id": run_id,
        "set_id": set_id,
        "collection": "docs",
        "params": {"k_values": [1]},
        "total": 1,
        "created_at": NOW,
    }


@pytest.fixture
def rag(tmp_path: Path) -> Iterator[RAGEngine]:
    engine = make_engine(tmp_path)
    engine.create_collection("docs")
    yield engine
    engine.close()


@pytest.fixture
def store(rag: RAGEngine) -> SQLiteStore:
    return rag.store


def test_schema_version(store: SQLiteStore) -> None:
    assert store.schema_version == len(MIGRATIONS) == 3


def test_sets(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    with pytest.raises(ConflictError):
        store.create_eval_set(eval_set("s2"))
    store.create_eval_set(eval_set("s2", "other"))
    listed = store.list_eval_sets("docs", 10, 0)
    assert [s["id"] for s in listed] == ["s2", "s1"] and "items" not in listed[0]
    assert listed[0]["item_count"] == 1
    found = store.get_eval_set("docs", "s1")
    assert found is not None and found["items"][0]["id"] == "q1"
    assert store.get_eval_set("other", "s1") is None
    assert store.delete_eval_set("docs", "s2")
    assert not store.delete_eval_set("docs", "s2")


def test_one_run_at_a_time_and_its_lifecycle(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    with pytest.raises(EvaluationBusyError):
        store.create_eval_run(run("r2"))
    assert store.unfinished_eval_runs() == ["r1"]
    with pytest.raises(ConflictError):
        store.delete_eval_set("docs", "s1")
    with pytest.raises(ConflictError):
        store.delete_eval_run("r1", "docs")

    assert store.start_eval_run("r1", {"documents": 1}, NOW)
    assert not store.start_eval_run("r1", {}, NOW)  # only a queued run starts
    result = {"position": 0, "item_id": "q1", "metrics": None}
    assert store.add_eval_result("r1", 0, "q1", result, errors=0)
    store.finish_eval_run("r1", "completed", {"questions": 1}, None, NOW)

    got = store.get_eval_run("r1", "docs")
    assert got is not None
    assert got["status"] == "completed" and got["processed"] == 1 and got["errors"] == 0
    assert got["snapshot"] == {"documents": 1} and got["aggregates"] == {"questions": 1}
    assert got["error"] is None and got["started_at"] == NOW and got["finished_at"] == NOW
    assert store.get_eval_run("r1", "elsewhere") is None
    assert store.list_eval_results("r1") == [result]
    assert store.unfinished_eval_runs() == []

    store.create_eval_run(run("r2"))  # the server is free again
    assert [r["id"] for r in store.list_eval_runs("s1", 10, 0)] == ["r2", "r1"]
    assert store.delete_eval_run("r1", "docs") and store.get_eval_run("r1") is None
    assert not store.delete_eval_run("r1", "docs")


def test_deleting_the_collection_removes_sets_runs_and_results(
    rag: RAGEngine, store: SQLiteStore
) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    store.start_eval_run("r1", {}, NOW)
    store.add_eval_result("r1", 0, "q1", {"position": 0}, errors=0)
    rag.delete_collection("docs")
    assert store.get_eval_run("r1") is None
    assert not store.add_eval_result("r1", 1, "q2", {"position": 1}, errors=0)
    assert store.list_eval_results("r1") == []


def test_set_for_a_missing_collection_is_not_a_name_conflict(store: SQLiteStore) -> None:
    missing = {**eval_set(), "collection": "nowhere"}
    with pytest.raises(CollectionNotFoundError):
        store.create_eval_set(missing)


def test_deleting_a_set_of_another_collection_finds_nothing(
    rag: RAGEngine, store: SQLiteStore
) -> None:
    rag.create_collection("other")
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    assert not store.delete_eval_set("other", "s1")  # not a conflict with the run in docs


def test_results_only_go_to_a_running_run_and_finishing_is_final(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    assert not store.add_eval_result("r1", 0, "q1", {"position": 0}, errors=0)  # still queued
    assert store.list_eval_results("r1") == []
    store.start_eval_run("r1", {}, NOW)
    assert store.add_eval_result("r1", 0, "q1", {"position": 0}, errors=0)
    assert store.finish_eval_run("r1", "cancelled", {"questions": 1}, None, NOW)
    assert not store.finish_eval_run("r1", "completed", {"questions": 2}, None, "later")
    assert not store.add_eval_result("r1", 1, "q2", {"position": 1}, errors=1)
    got = store.get_eval_run("r1")
    assert got is not None and got["status"] == "cancelled" and got["processed"] == 1
    assert got["errors"] == 0 and got["aggregates"] == {"questions": 1}
    assert got["finished_at"] == NOW
    assert len(store.list_eval_results("r1")) == 1


def test_a_queued_run_can_be_finished(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    assert store.finish_eval_run("r1", "cancelled", {}, None, NOW)
    assert store.unfinished_eval_runs() == []


def test_evaluation_json_keeps_unicode_readable(store: SQLiteStore) -> None:
    item = {"id": "q1", "question": "café?", "relevant": {}, "answers": [], "answerable": True}
    store.create_eval_set({**eval_set(), "items": [item]})
    store.create_eval_run(run())
    store.start_eval_run("r1", {"note": "é"}, NOW)
    store.add_eval_result("r1", 0, "q1", {"text": "é"}, errors=0)
    for sql in (
        "SELECT items FROM eval_sets",
        "SELECT snapshot FROM eval_runs",
        "SELECT result FROM eval_results",
    ):
        assert "é" in store._query(sql)[0][0]
    found = store.get_eval_set("docs", "s1")
    assert found is not None and found["items"][0]["question"] == "café?"


def test_deleting_a_set_or_run_removes_its_results(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    store.start_eval_run("r1", {}, NOW)
    store.add_eval_result("r1", 0, "q1", {"position": 0}, errors=0)
    store.finish_eval_run("r1", "completed", {}, None, NOW)
    store.create_eval_run(run("r2"))
    store.start_eval_run("r2", {}, NOW)
    store.add_eval_result("r2", 0, "q1", {"position": 0}, errors=0)
    store.finish_eval_run("r2", "completed", {}, None, NOW)

    assert store.delete_eval_run("r1", "docs")
    assert store.list_eval_results("r1") == [] and len(store.list_eval_results("r2")) == 1
    assert store.delete_eval_set("docs", "s1")
    assert store.get_eval_run("r2") is None and store.list_eval_results("r2") == []


def test_paging(store: SQLiteStore) -> None:
    for n in range(3):
        store.create_eval_set(eval_set(f"s{n}", f"set{n}"))
    assert [s["id"] for s in store.list_eval_sets("docs", 10, 0)] == ["s2", "s1", "s0"]
    assert [s["id"] for s in store.list_eval_sets("docs", 1, 1)] == ["s1"]
    assert store.list_eval_sets("docs", 10, 3) == []
    for n in range(3):
        store.create_eval_run(run(f"r{n}", "s0"))
        store.finish_eval_run(f"r{n}", "completed", {}, None, NOW)
    assert [r["id"] for r in store.list_eval_runs("s0", 10, 0)] == ["r2", "r1", "r0"]
    assert [r["id"] for r in store.list_eval_runs("s0", 1, 1)] == ["r1"]
    assert store.list_eval_runs("s0", 10, 3) == []


def test_unfinished_runs_keep_insertion_order_for_equal_timestamps(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    with store._transaction() as conn:  # bypasses the one-run-at-a-time check
        for run_id in ("z", "a"):
            conn.execute(
                "INSERT INTO eval_runs (id, set_id, collection, status, params, total, processed, "
                "errors, created_at) VALUES (?, 's1', 'docs', 'queued', '{}', 1, 0, 0, ?)",
                (run_id, NOW),
            )
    assert store.unfinished_eval_runs() == ["z", "a"]


def test_upgrade_from_schema_v2_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "v2.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(f"BEGIN; {MIGRATIONS[0]} {MIGRATIONS[1]} PRAGMA user_version = 2; COMMIT;")
    conn.execute("INSERT INTO collections VALUES ('docs', 'hashing', 'h', 8, 'cosine', ?)", (NOW,))
    conn.execute(
        "INSERT INTO documents VALUES ('d1', 'docs', 'a.md', 'A', NULL, 'text/markdown', 'f', 1, "
        "5, 0, '{}', ?, ?)",
        (NOW, NOW),
    )
    conn.commit()
    conn.close()
    store = SQLiteStore(path)
    try:
        assert store.schema_version == 3
        assert store._query("SELECT id FROM documents")[0][0] == "d1"
        assert store._query("SELECT name FROM collections")[0][0] == "docs"
        store.create_eval_set(eval_set())
        assert store.get_eval_set("docs", "s1") is not None
    finally:
        store.close()


def test_latest_run_of_each_set_in_one_query(store: SQLiteStore) -> None:
    for n in range(2):
        store.create_eval_set(eval_set(f"s{n}", f"set{n}"))
    for run_id in ("r0", "r1"):  # equal timestamps: the later insert is the newer run
        store.create_eval_run(run(run_id, "s0"))
        store.finish_eval_run(run_id, "completed", {}, None, NOW)
    latest = store.latest_eval_runs(["s0", "s1"])
    assert list(latest) == ["s0"] and latest["s0"]["id"] == "r1"
    assert latest["s0"]["status"] == "completed" and "newest" not in latest["s0"]
    assert store.latest_eval_runs([]) == {}


def test_results_are_paged_in_set_order(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    store.start_eval_run("r1", {}, NOW)
    for position in range(3):
        store.add_eval_result("r1", position, f"q{position}", {"position": position}, errors=0)
    assert [r["position"] for r in store.list_eval_results("r1", 2, 1)] == [1, 2]
    assert [r["position"] for r in store.list_eval_results("r1", None, 1)] == [1, 2]
    assert [r["position"] for r in store.list_eval_results("r1")] == [0, 1, 2]
    assert store.count_eval_results("r1") == 3 and store.count_eval_results("none") == 0
