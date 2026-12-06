"""Server limits through the API: per-key rates, quotas, the ingestion queue and /usage."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

DOC = b"# Errors\n\nECONNRESET means the connection was reset by the peer.\n"


def client_for(tmp_path: Path, **api: object) -> Iterator[TestClient]:
    rag = make_engine(tmp_path, generator=FakeGenerator("It was reset by the peer [1]."))
    rag.create_collection("docs")
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    with TestClient(create_app(settings, engine=rag)) as client:
        yield client
    rag.close()


def key(name: str, **limits: object) -> dict[str, object]:
    return {"name": name, "sha256": hash_key(f"secret-{name}"), **limits}


def auth(name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer secret-{name}"}


def upload(client: TestClient, data: bytes = DOC, *, name: str = "a.md", **headers: str):
    return client.post(
        "/api/v1/ingestion?wait=true",
        data={"collection": "docs"},
        files=[("files", (name, data, "text/markdown"))],
        headers=headers,
    )


def ask(client: TestClient, **headers: str):
    return client.post(
        "/api/v1/query",
        json={"collection": "docs", "question": "What does ECONNRESET mean?"},
        headers=headers,
    )


def test_per_key_rate_limit_overrides_the_default(tmp_path: Path) -> None:
    keys = [key("slow", rate_limit_per_minute=1), key("free", rate_limit_per_minute=0)]
    for client in client_for(tmp_path, api_keys=keys, rate_limit_per_minute=2):
        assert client.get("/api/v1/models", headers=auth("slow")).status_code == 200
        refused = client.get("/api/v1/models", headers=auth("slow"))
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(refused.headers["retry-after"]) <= 60
        codes = {client.get("/api/v1/models", headers=auth("free")).status_code for _ in range(5)}
        assert codes == {200}


def test_query_quota(tmp_path: Path) -> None:
    keys = [key("q", queries_per_day=1)]
    for client in client_for(tmp_path, api_keys=keys):
        assert upload(client, **auth("q")).status_code == 200
        assert ask(client, **auth("q")).status_code == 200
        refused = ask(client, **auth("q"))
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "quota_exceeded"
        assert 1 <= int(refused.headers["retry-after"]) <= 86400
        usage = client.get("/api/v1/usage", headers=auth("q")).json()
        assert usage["key"] == "q"
        assert usage["used"] == {"queries": 1, "upload_bytes": 0}  # no byte quota: not counted
        assert usage["limits"]["queries_per_day"] == 1
        assert usage["limits"]["upload_bytes_per_day"] is None


def test_multi_step_retrieval_counts_as_a_query(tmp_path: Path) -> None:
    keys = [key("q", queries_per_day=1)]
    for client in client_for(tmp_path, api_keys=keys):
        assert upload(client, **auth("q")).status_code == 200

        def retrieve(http: TestClient = client, **body: object):
            payload = {"collection": "docs", "query": "ECONNRESET", **body}
            return http.post("/api/v1/retrieval", json=payload, headers=auth("q"))

        single = retrieve()
        assert single.status_code == 200
        assert all(stage["name"] != "multi_step" for stage in single.json()["trace"]["stages"])
        multi = retrieve(multi_step=True)
        assert multi.status_code == 200
        stages = {stage["name"]: stage for stage in multi.json()["trace"]["stages"]}
        assert stages["multi_step"]["detail"]["rounds"][0]["query"] == "ECONNRESET"
        assert retrieve().status_code == 200  # single-step retrieval is never charged
        assert retrieve(graph=True).status_code == 200  # nor graph expansion: no model
        refused = retrieve(multi_step=True)
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "quota_exceeded"
        assert ask(client, **auth("q")).status_code == 429


def test_upload_quota_refusals_are_not_charged(tmp_path: Path) -> None:
    keys = [key("u", upload_bytes_per_day=len(DOC) + 10)]
    for client in client_for(tmp_path, api_keys=keys):
        assert upload(client, **auth("u")).status_code == 200
        refused = upload(client, name="b.md", **auth("u"))
        assert refused.status_code == 429 and refused.json()["error"]["code"] == "quota_exceeded"
        assert client.get("/api/v1/usage", headers=auth("u")).json()["used"]["upload_bytes"] == len(
            DOC
        )
        assert upload(client, b"# Tiny\n", name="c.md", **auth("u")).status_code == 200


def test_upload_larger_than_the_queue_is_refused_and_not_stored(tmp_path: Path) -> None:
    keys = [key("u", upload_bytes_per_day=10_000)]
    for client in client_for(tmp_path, api_keys=keys, ingestion_queue_bytes=20):
        refused = upload(client, **auth("u"))
        assert refused.status_code == 413
        assert client.get("/api/v1/usage", headers=auth("u")).json()["used"]["upload_bytes"] == 0
        documents = client.get("/api/v1/collections/docs/documents", headers=auth("u")).json()
        assert documents["items"] == []


def test_background_upload_goes_through_the_queue(tmp_path: Path) -> None:
    for client in client_for(tmp_path):
        response = client.post(
            "/api/v1/ingestion",
            data={"collection": "docs", "metadata": json.dumps({"team": "net"})},
            files=[("files", ("a.md", DOC, "text/markdown"))],
        )
        assert response.status_code == 202
        assert response.json()["status"] in {"queued", "running", "completed"}
        job_id = response.json()["id"]
        for _ in range(200):
            job = client.get(f"/api/v1/ingestion/{job_id}").json()
            if job["status"] == "completed":
                break
        assert job["status"] == "completed" and job["processed"] == 1


def test_usage_without_api_keys(tmp_path: Path) -> None:
    for client in client_for(tmp_path, rate_limit_per_minute=30, max_concurrent_requests_per_key=4):
        usage = client.get("/api/v1/usage").json()
        assert usage["key"] is None
        assert usage["limits"] == {
            "rate_limit_per_minute": 30,
            "max_concurrent_requests": 4,
            "queries_per_day": None,
            "upload_bytes_per_day": None,
        }
        assert usage["used"] == {"queries": 0, "upload_bytes": 0}


def test_request_timeout_applies_to_api_routes(tmp_path: Path) -> None:
    import time

    rag_slow = FakeGenerator("Slow [1].")
    original = rag_slow.generate

    def slow_generate(*args: object, **kwargs: object):
        time.sleep(1.0)
        return original(*args, **kwargs)  # type: ignore[arg-type]

    rag_slow.generate = slow_generate  # type: ignore[method-assign]
    rag = make_engine(tmp_path, generator=rag_slow)
    rag.create_collection("docs")
    api_settings = ApiSettings.model_validate(
        {**rag.settings.api.model_dump(), "request_timeout_s": 0.2}
    )
    settings = rag.settings.model_copy(update={"api": api_settings})
    with TestClient(create_app(settings, engine=rag)) as client:
        assert upload(client).status_code == 200
        response = ask(client)
        assert response.status_code == 504
        assert response.json()["error"]["code"] == "request_timeout"
        assert response.headers["x-request-id"]
        assert client.get("/api/v1/health").status_code == 200
    rag.close()
