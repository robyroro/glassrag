"""Evaluation endpoints with an injected offline engine."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings
from rag_engine.core.errors import GenerationError
from rag_engine.evaluation.live import LiveEvaluator

DOCS = {
    "errors.md": b"# Errors\n\nECONNRESET means the peer reset the TCP connection.",
    "timeouts.md": b"# Timeouts\n\nETIMEDOUT means the peer did not answer in time.",
}
SET = "\n".join(
    json.dumps(item)
    for item in [
        {"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"]},
        {
            "id": "timeout",
            "question": "What does ETIMEDOUT mean?",
            "relevant": {"timeouts.md": 1, "gone.md": 2},
        },
    ]
).encode()
BASE = "/api/v1/collections/docs"


@pytest.fixture(autouse=True)
def runs_inline(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run evaluations inside the request so responses can be checked right away.

    Tests marked ``threaded`` keep the real background thread.
    """
    if request.node.get_closest_marker("threaded") is None:
        monkeypatch.setattr(LiveEvaluator, "launch", LiveEvaluator.execute)


@contextmanager
def serve(
    tmp_path: Path, *, generator: object | None = None, **api: Any
) -> Iterator[tuple[TestClient, RAGEngine]]:
    rag = make_engine(tmp_path, generator=generator)
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    with TestClient(create_app(settings, engine=rag)) as client:
        yield client, rag
    rag.close()


def seed(client: TestClient, **headers: str) -> str:
    created = client.post("/api/v1/collections", json={"name": "docs"}, headers=headers)
    assert created.status_code == 201
    for name, data in DOCS.items():
        response = client.post(
            "/api/v1/ingestion?wait=true",
            data={"collection": "docs"},
            files=[("files", (name, data, "text/markdown"))],
            headers=headers,
        )
        assert response.status_code == 200, response.text
    return upload(client, "smoke", headers=headers).json()["id"]


def upload(
    client: TestClient, name: str, data: bytes = SET, headers: dict[str, str] | None = None
) -> Any:
    return client.post(
        f"{BASE}/eval-sets",
        data={"name": name, "description": "two questions"},
        files={"file": ("set.jsonl", data, "application/jsonl")},
        headers=headers or {},
    )


def start(client: TestClient, set_id: str, **params: Any) -> dict[str, Any]:
    response = client.post(f"{BASE}/eval-sets/{set_id}/runs", json=params)
    assert response.status_code == 202, response.text
    return response.json()


def test_upload_run_inspect_compare_and_delete(tmp_path: Path) -> None:
    with serve(tmp_path, generator=FakeGenerator("Reset [1].")) as (client, _):
        assert client.post("/api/v1/collections", json={"name": "docs"}).status_code == 201
        for name, data in DOCS.items():
            client.post(
                "/api/v1/ingestion?wait=true",
                data={"collection": "docs"},
                files=[("files", (name, data, "text/markdown"))],
            )
        created = upload(client, "smoke")
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["item_count"] == 2 and body["description"] == "two questions"
        assert body["missing_documents"] == [{"source_key": "gone.md", "item_ids": ["timeout"]}]
        set_id = body["id"]

        listed = client.get(f"{BASE}/eval-sets").json()
        assert listed["items"][0]["name"] == "smoke" and listed["items"][0]["latest_run"] is None
        detail = client.get(f"{BASE}/eval-sets/{set_id}").json()
        assert [item["id"] for item in detail["items"]] == ["reset", "timeout"]

        first = start(client, set_id, mode="sparse", k_values=[1, 3])
        assert first["status"] == "queued"
        run = client.get(f"{BASE}/eval-runs/{first['id']}").json()
        assert run["status"] == "completed" and run["aggregates"]["retrieval"]["recall@1"] == 0.75

        page = client.get(f"{BASE}/eval-runs/{first['id']}/results?sort=ndcg@3&limit=1").json()
        assert page["total"] == 2 and page["next_offset"] == 1
        assert page["items"][0]["item_id"] == "timeout"

        second = start(client, set_id, mode="hybrid", k_values=[1, 3])
        comparison = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        ).json()
        assert comparison["metric"] == "ndcg@3"
        assert {"field": "mode", "base": "sparse", "candidate": "hybrid"} in comparison[
            "parameter_changes"
        ]
        assert comparison["skipped"] == 0
        assert comparison["partial"] == {"base": False, "candidate": False}

        runs = client.get(f"{BASE}/eval-sets/{set_id}/runs").json()["items"]
        assert [r["id"] for r in runs] == [second["id"], first["id"]]
        latest = client.get(f"{BASE}/eval-sets").json()["items"][0]["latest_run"]
        assert latest["id"] == second["id"]
        assert client.get(f"{BASE}/eval-sets/{set_id}").json()["latest_run"]["id"] == second["id"]

        ended = client.post(f"{BASE}/eval-runs/{second['id']}/cancel")
        assert ended.status_code == 409 and ended.json()["error"]["code"] == "conflict"
        no_errors = client.get(f"{BASE}/eval-runs/{second['id']}/results?filter=errors").json()
        assert no_errors["items"] == [] and no_errors["total"] == 0
        assert no_errors["next_offset"] is None
        too_many = client.get(f"{BASE}/eval-runs/{second['id']}/results?limit=201")
        assert too_many.status_code == 422

        assert client.delete(f"{BASE}/eval-runs/{first['id']}").status_code == 204
        missing = client.get(f"{BASE}/eval-runs/{first['id']}")
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
        assert client.delete(f"{BASE}/eval-sets/{set_id}").status_code == 204
        assert client.get(f"{BASE}/eval-sets/{set_id}").status_code == 404


def test_rejected_sets_list_every_problem(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        client.post("/api/v1/collections", json={"name": "docs"})
        response = upload(client, "bad", b'{"question": ""}\nnot json\n')
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "eval_set_rejected"
        assert [d["line"] for d in error["details"]] == [1, 1, 2]
        assert upload(client, "smoke").status_code == 201
        duplicate = upload(client, "smoke")
        assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "conflict"
        unknown = client.post(
            "/api/v1/collections/nope/eval-sets",
            data={"name": "smoke"},
            files={"file": ("set.jsonl", SET, "application/jsonl")},
        )
        assert unknown.json()["error"]["code"] == "collection_not_found"


def test_busy_server_and_active_runs(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, rag):
        set_id = seed(client)
        rag.store.create_eval_run(
            {
                "id": "queued-run",
                "set_id": set_id,
                "collection": "docs",
                "params": {"k_values": [1], "answers": False},
                "total": 2,
                "created_at": "2026-12-01T10:00:00+00:00",
            }
        )
        busy = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "evaluation_busy"
        assert client.delete(f"{BASE}/eval-sets/{set_id}").status_code == 409
        assert client.delete(f"{BASE}/eval-runs/queued-run").status_code == 409
        cancelled = client.post(f"{BASE}/eval-runs/queued-run/cancel")
        assert cancelled.status_code == 202 and cancelled.json()["id"] == "queued-run"
        compare = client.get(f"{BASE}/eval-runs/compare?base=queued-run&candidate=queued-run")
        assert compare.status_code == 400


def test_parameters_and_generation(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        set_id = seed(client)
        no_model = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={"answers": True})
        assert no_model.status_code == 503
        assert no_model.json()["error"]["code"] == "configuration_error"
        for params in ({"k_values": [0]}, {"temperature": 0.2}, {"unknown": 1}):
            response = client.post(f"{BASE}/eval-sets/{set_id}/runs", json=params)
            assert response.status_code == 422
        run = start(client, set_id)
        assert run["params"]["k_values"] == [1, 5, 10]
        bad_sort = client.get(f"{BASE}/eval-runs/{run['id']}/results?sort=bogus")
        assert bad_sort.status_code == 400
        absent = client.get(f"{BASE}/eval-runs/{run['id']}/results?sort=ndcg@50")
        assert absent.status_code == 400
        assert "not available in this run" in absent.json()["error"]["message"]


def test_runs_of_different_sets_are_not_compared(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        first_set = seed(client)
        second_set = upload(client, "other").json()["id"]
        first = start(client, first_set, mode="sparse")
        second = start(client, second_set, mode="sparse")
        response = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        )
        assert response.status_code == 400 and "same evaluation set" in response.text


def test_collection_scoped_keys_and_upload_limit(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    with serve(tmp_path, api_keys=keys, max_upload_bytes=64) as (client, _):
        admin = {"X-API-Key": "admin-key"}
        created = client.post("/api/v1/collections", json={"name": "docs"}, headers=admin)
        assert created.status_code == 201
        forbidden = client.get(f"{BASE}/eval-sets", headers={"X-API-Key": "reader-key"})
        assert forbidden.status_code == 403
        too_big = upload(client, "smoke", headers=admin)
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "payload_too_large"


def test_startup_marks_unfinished_runs_interrupted(tmp_path: Path) -> None:
    rag = make_engine(tmp_path)
    app = create_app(rag.settings, engine=rag)
    with TestClient(app) as client:
        set_id = seed(client)
    rag.store.create_eval_run(
        {
            "id": "left-running",
            "set_id": set_id,
            "collection": "docs",
            "params": {"k_values": [1], "answers": False},
            "total": 2,
            "created_at": "2026-12-01T10:00:00+00:00",
        }
    )
    with TestClient(create_app(rag.settings, engine=rag)) as client:
        run = client.get(f"{BASE}/eval-runs/left-running").json()
        assert run["status"] == "interrupted" and run["aggregates"]["partial"] is True
    rag.close()


def test_openapi_lists_the_evaluation_paths(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        response = client.get("/openapi.json")
        assert response.status_code == 200
        paths = response.json()["paths"]
        expected = {
            "/api/v1/collections/{name}/eval-sets",
            "/api/v1/collections/{name}/eval-sets/{set_id}",
            "/api/v1/collections/{name}/eval-sets/{set_id}/runs",
            "/api/v1/collections/{name}/eval-runs/compare",
            "/api/v1/collections/{name}/eval-runs/{run_id}",
            "/api/v1/collections/{name}/eval-runs/{run_id}/results",
            "/api/v1/collections/{name}/eval-runs/{run_id}/cancel",
        }
        assert expected <= set(paths)


def _routes(set_id: str, run_id: str, other_run_id: str) -> dict[str, Any]:
    """Every evaluation route as (method, path suffix, request kwargs, has an ID in the path)."""
    sets = "/eval-sets"
    runs = "/eval-runs"
    file = {"file": ("set.jsonl", SET, "application/jsonl")}
    return {
        "create_set": ("post", sets, {"data": {"name": "again"}, "files": file}, False),
        "list_sets": ("get", sets, {}, False),
        "get_set": ("get", f"{sets}/{set_id}", {}, True),
        "delete_set": ("delete", f"{sets}/{set_id}", {}, True),
        "start_run": ("post", f"{sets}/{set_id}/runs", {"json": {}}, True),
        "list_runs": ("get", f"{sets}/{set_id}/runs", {}, True),
        "compare": ("get", f"{runs}/compare?base={run_id}&candidate={other_run_id}", {}, True),
        "get_run": ("get", f"{runs}/{run_id}", {}, True),
        "results": ("get", f"{runs}/{run_id}/results", {}, True),
        "cancel": ("post", f"{runs}/{run_id}/cancel", {}, True),
        "delete_run": ("delete", f"{runs}/{run_id}", {}, True),
    }


@pytest.mark.parametrize("route", list(_routes("s", "r", "q")))
def test_evaluation_routes_respect_collection_scope(tmp_path: Path, route: str) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    with serve(tmp_path, api_keys=keys) as (client, _):
        admin = {"X-API-Key": "admin-key"}
        set_id = seed(client, **admin)
        first = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={}, headers=admin).json()
        second = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={}, headers=admin).json()
        assert (
            client.post("/api/v1/collections", json={"name": "other"}, headers=admin).status_code
            == 201
        )
        method, suffix, kwargs, has_id = _routes(set_id, first["id"], second["id"])[route]

        denied = client.request(
            method, f"{BASE}{suffix}", headers={"X-API-Key": "reader-key"}, **kwargs
        )
        assert denied.status_code == 403, denied.text

        # Access is checked before any lookup, so unknown IDs are 403 too, never 404.
        method, suffix, kwargs, _ = _routes("missing", "missing", "missing")[route]
        unknown = client.request(
            method, f"{BASE}{suffix}", headers={"X-API-Key": "reader-key"}, **kwargs
        )
        assert unknown.status_code == 403, unknown.text

        if has_id:
            elsewhere = client.request(
                method,
                f"/api/v1/collections/other{suffix}",
                headers=admin,
                **kwargs,
            )
            assert elsewhere.status_code == 404, elsewhere.text
            assert elsewhere.json()["error"]["code"] == "not_found"


def test_result_pages_report_the_total_and_sets_their_latest_run(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        set_id = seed(client)
        run = start(client, set_id)
        url = f"{BASE}/eval-runs/{run['id']}/results"
        first = client.get(f"{url}?limit=1").json()
        assert [r["item_id"] for r in first["items"]] == ["reset"]
        assert first["total"] == 2 and first["next_offset"] == 1
        last = client.get(f"{url}?limit=1&offset=1").json()
        assert [r["item_id"] for r in last["items"]] == ["timeout"]
        assert last["next_offset"] is None
        by_metric = client.get(f"{url}?limit=1&sort=ndcg@1").json()
        assert by_metric["total"] == 2 and by_metric["next_offset"] == 1
        failed = client.get(f"{url}?filter=errors").json()
        assert failed["items"] == [] and failed["total"] == 0
        sets = client.get(f"{BASE}/eval-sets").json()["items"]
        assert sets[0]["latest_run"]["id"] == run["id"]


def _json(value: Any) -> Any:
    return json.loads(json.dumps(value))


def test_typed_responses_keep_exactly_what_the_evaluator_produced(tmp_path: Path) -> None:
    def respond(messages: Any) -> str:
        if any("What does ETIMEDOUT mean?" in m.content for m in messages):
            raise GenerationError("fake", "timeout", "the model timed out")
        return "Reset [1]."

    with serve(tmp_path, generator=FakeGenerator(respond)) as (client, rag):
        set_id = seed(client)
        first = start(client, set_id)
        second = start(client, set_id, answers=True)
        evaluator = LiveEvaluator(rag)

        run = client.get(f"{BASE}/eval-runs/{second['id']}").json()
        assert run == _json(evaluator.require_run("docs", second["id"]))
        assert run["aggregates"]["answers"]["scored_answers"] == 0

        page = client.get(f"{BASE}/eval-runs/{second['id']}/results").json()
        assert page["items"] == _json(evaluator.results("docs", second["id"]))
        ok, failed = page["items"]
        assert "error" not in ok and "answer" in ok
        assert failed["error"]["code"] == "generation_error" and "metrics" not in failed

        detail = client.get(f"{BASE}/eval-sets/{set_id}").json()
        latest = evaluator.list_runs("docs", set_id, 1, 0)[0]
        assert detail == _json(evaluator.require_set("docs", set_id) | {"latest_run": latest})
        sets = client.get(f"{BASE}/eval-sets").json()["items"]
        assert sets == _json(evaluator.list_sets("docs", 100, 0))
        runs = client.get(f"{BASE}/eval-sets/{set_id}/runs").json()["items"]
        assert runs == _json(evaluator.list_runs("docs", set_id, 100, 0))

        comparison = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        ).json()
        assert comparison == _json(evaluator.compare("docs", first["id"], second["id"], None))


def test_openapi_describes_the_evaluation_payloads(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in ("EvalRun", "EvalAggregates", "EvalResult", "EvalComparison", "EvalSet"):
        assert name in schemas, name
    assert any(name.startswith("RunParams") for name in schemas)
    assert schemas["EvalRun"]["properties"]["status"]["enum"] == [
        "queued",
        "running",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
    ]


@pytest.mark.threaded
def test_server_shutdown_interrupts_a_running_evaluation(tmp_path: Path) -> None:
    import threading

    answering = threading.Event()

    def respond(messages: Any) -> str:
        answering.set()
        threading.Event().wait(0.3)
        return "Reset [1]."

    rag = make_engine(tmp_path, generator=FakeGenerator(respond))
    with TestClient(create_app(rag.settings, engine=rag)) as client:
        set_id = seed(client)
        run = start(client, set_id, answers=True, mode="sparse")
        assert answering.wait(5)
    # Leaving the client ran the lifespan shutdown, which stopped the run.
    stored = LiveEvaluator(rag).require_run("docs", run["id"])
    rag.close()
    assert stored["status"] == "interrupted" and stored["processed"] == 1
