"""SQLite storage of evaluation sets, runs and results."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.core.errors import ConflictError, EvaluationBusyError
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
