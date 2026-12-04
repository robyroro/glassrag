"""Each endpoint's request, described once, and how responses are read."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from rag_engine.client import _operations as ops
from rag_engine.client.errors import ApiError

CASES: list[tuple[ops.Operation[Any], str, str, Any, Any, bool]] = [
    (ops.health(), "GET", "/health", None, None, True),
    (ops.ready(), "GET", "/health/ready", None, None, False),
    (ops.models(), "GET", "/models", None, None, True),
    (ops.metrics(), "GET", "/metrics", None, None, True),
    (ops.list_collections(10, 20), "GET", "/collections", {"limit": 10, "offset": 20}, None, True),
    (ops.get_collection("a b/c"), "GET", "/collections/a%20b%2Fc", None, None, True),
    (ops.create_collection("h"), "POST", "/collections", None, {"name": "h"}, False),
    (ops.delete_collection("h"), "DELETE", "/collections/h", None, None, False),
    (
        ops.list_documents("h", 5, 0),
        "GET",
        "/collections/h/documents",
        {"limit": 5, "offset": 0},
        None,
        True,
    ),
    (ops.get_document("h", "d1"), "GET", "/collections/h/documents/d1", None, None, True),
    (ops.list_chunks("h", "d1"), "GET", "/collections/h/documents/d1/chunks", None, None, True),
    (ops.delete_document("h", "d1"), "DELETE", "/collections/h/documents/d1", None, None, False),
    (
        ops.list_documents("h", 5, 0, "guide"),
        "GET",
        "/collections/h/documents",
        {"limit": 5, "offset": 0, "q": "guide"},
        None,
        True,
    ),
    (
        ops.update_document_metadata("h", "d/1", {"a": 1}, None),
        "PATCH",
        "/collections/h/documents/d%2F1",
        None,
        {"set": {"a": 1}, "remove": []},
        False,
    ),
    (
        ops.update_documents_metadata("h", ["d1", "d2"], None, ["a"]),
        "PATCH",
        "/collections/h/documents",
        None,
        {"document_ids": ["d1", "d2"], "set": {}, "remove": ["a"]},
        False,
    ),
    (
        ops.delete_documents("h", ("d1",)),
        "POST",
        "/collections/h/documents/delete",
        None,
        {"document_ids": ["d1"]},
        False,
    ),
    (ops.ingestion_job("j1"), "GET", "/ingestion/j1", None, None, True),
    (
        ops.retrieve("q", "h", {"top_k": 3, "mode": None}),
        "POST",
        "/retrieval",
        None,
        {"query": "q", "collection": "h", "top_k": 3},
        False,
    ),
    (
        ops.query("q", "h", {"temperature": 0.2}),
        "POST",
        "/query",
        None,
        {"question": "q", "collection": "h", "temperature": 0.2, "stream": False},
        False,
    ),
    (
        ops.list_sets("h", 500, 0),
        "GET",
        "/collections/h/eval-sets",
        {"limit": 500, "offset": 0},
        None,
        True,
    ),
    (ops.get_set("h", "s1"), "GET", "/collections/h/eval-sets/s1", None, None, True),
    (ops.delete_set("h", "s1"), "DELETE", "/collections/h/eval-sets/s1", None, None, False),
    (
        ops.start_run("h", "s1", {"mode": "dense", "answers": False}),
        "POST",
        "/collections/h/eval-sets/s1/runs",
        None,
        {"mode": "dense", "answers": False},
        False,
    ),
    (
        ops.list_runs("h", "s1", 100, 0),
        "GET",
        "/collections/h/eval-sets/s1/runs",
        {"limit": 100, "offset": 0},
        None,
        True,
    ),
    (ops.get_run("h", "r1"), "GET", "/collections/h/eval-runs/r1", None, None, True),
    (ops.cancel_run("h", "r1"), "POST", "/collections/h/eval-runs/r1/cancel", None, None, False),
    (ops.delete_run("h", "r1"), "DELETE", "/collections/h/eval-runs/r1", None, None, False),
    (
        ops.results("h", "r1", "ndcg@10", True, 200, 400),
        "GET",
        "/collections/h/eval-runs/r1/results",
        {"limit": 200, "offset": 400, "sort": "ndcg@10", "filter": "errors"},
        None,
        True,
    ),
    (
        ops.compare("h", "a", "b", None),
        "GET",
        "/collections/h/eval-runs/compare",
        {"base": "a", "candidate": "b"},
        None,
        True,
    ),
]


@pytest.mark.parametrize(("op", "method", "path", "params", "body", "retry"), CASES)
def test_operations_build_the_documented_requests(
    op: ops.Operation[Any], method: str, path: str, params: Any, body: Any, retry: bool
) -> None:
    assert (op.method, op.path, op.params, op.json, op.retry) == (method, path, params, body, retry)


def test_uploads_carry_form_fields_and_files() -> None:
    op = ops.upload("h", [("a.md", b"a"), ("b.md", b"b")], {"team": "net"}, wait=True)
    assert (op.method, op.path, op.params) == ("POST", "/ingestion", {"wait": "true"})
    assert op.data == {"collection": "h", "metadata": json.dumps({"team": "net"})}
    assert [field for field, _ in op.uploads] == ["files", "files"]
    assert ops.upload("h", [("a.md", b"a")], None, wait=False).params is None
    with pytest.raises(ValueError, match="at least one file"):
        ops.upload("h", [], None, wait=False)
    upload = ops.upload_set("h", "smoke", ("set.jsonl", b"{}"), None)
    assert (upload.path, upload.data, upload.uploads[0][0]) == (
        "/collections/h/eval-sets",
        {"name": "smoke"},
        "file",
    )


def test_query_bodies_for_streaming() -> None:
    assert ops.query_body("q", "h", {"top_k": None, "rerank": False}, stream=True) == {
        "question": "q",
        "collection": "h",
        "rerank": False,
        "stream": True,
    }


def test_finish_parses_or_raises() -> None:
    error = httpx.Response(404, json={"error": {"code": "not_found", "message": "gone"}})
    with pytest.raises(ApiError) as caught:
        ops.finish(ops.get_run("h", "r1"), error, "req")
    assert caught.value.code == "not_found" and caught.value.request_id == "req"
    down = httpx.Response(503, json={"status": "unavailable", "checks": {"vector_store": False}})
    assert ops.finish(ops.ready(), down, "req").status == "unavailable"
    assert ops.finish(ops.delete_collection("h"), httpx.Response(204), "req") is None
    chunks = httpx.Response(200, json={"items": []})
    assert ops.finish(ops.list_chunks("h", "d1"), chunks, "req") == []


def test_access_group_operations() -> None:
    op = ops.upload("h", [("a.md", b"a")], None, wait=False, access_groups=["legal"])
    assert op.data == {"collection": "h", "access_groups": json.dumps(["legal"])}
    assert ops.upload("h", [("a.md", b"a")], None, wait=False, access_groups=[]).data == {
        "collection": "h",
        "access_groups": "[]",
    }
    with pytest.raises(TypeError):
        ops.upload("h", [("a.md", b"a")], None, wait=False, access_groups="legal")
    put = ops.set_access_groups("h", "d/1", ["hr"])
    assert (put.method, put.path, put.json) == (
        "PUT",
        "/collections/h/documents/d%2F1/access",
        {"access_groups": ["hr"]},
    )
    with pytest.raises(TypeError):
        ops.set_access_groups("h", "d", "hr")
