"""REST API tests with an injected offline engine."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

DOC = b"# Errors\n\nECONNRESET means the peer reset the TCP connection with an RST segment."


def client_for(tmp_path: Path, **api: object) -> Iterator[TestClient]:
    rag = make_engine(tmp_path, generator=FakeGenerator("It was reset by the peer [1]."))
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    app = create_app(settings, engine=rag)
    with TestClient(app) as client:
        yield client
    rag.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    yield from client_for(tmp_path)


def upload(client: TestClient, name: str = "errors.md", data: bytes = DOC, **headers: str) -> dict:
    response = client.post(
        "/api/v1/ingestion?wait=true",
        data={"collection": "docs", "metadata": json.dumps({"team": "net"})},
        files=[("files", (name, data, "text/markdown"))],
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health_and_request_ids(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    assert response.json()["status"] == "ok"
    assert response.headers["x-request-id"] == "abc-123"
    assert response.headers["x-content-type-options"] == "nosniff"
    bad = client.get("/api/v1/health", headers={"X-Request-ID": "x" * 200})
    assert bad.headers["x-request-id"] != "x" * 200
    assert client.get("/api/v1/health/ready").json()["checks"] == {
        "metadata_store": True,
        "vector_store": True,
    }


def test_end_to_end_flow(client: TestClient) -> None:
    assert client.post("/api/v1/collections", json={"name": "docs"}).status_code == 201
    assert (
        client.post("/api/v1/collections", json={"name": "docs"}).json()["error"]["code"]
        == "conflict"
    )
    job = upload(client)
    assert job["status"] == "completed" and job["items"][0]["status"] == "indexed"
    assert client.get(f"/api/v1/ingestion/{job['id']}").json()["processed"] == 1

    docs = client.get("/api/v1/collections/docs/documents").json()
    assert docs["items"][0]["metadata"]["team"] == "net" and docs["next_offset"] is None
    doc_id = docs["items"][0]["id"]
    chunks = client.get(f"/api/v1/collections/docs/documents/{doc_id}/chunks").json()["items"]
    assert chunks and chunks[0]["metadata"]["location"]["heading_path"] == ["Errors"]

    retrieval = client.post(
        "/api/v1/retrieval",
        json={"query": "ECONNRESET", "collection": "docs", "filters": {"team": "net"}},
    )
    body = retrieval.json()
    assert body["hits"][0]["chunk"]["metadata"]["document_id"] == doc_id
    assert [s["name"] for s in body["trace"]["stages"]][-2:] == ["fusion", "graph"]

    answer = client.post(
        "/api/v1/query", json={"question": "What is ECONNRESET?", "collection": "docs"}
    ).json()
    assert answer["status"] == "answered" and answer["citations"][0]["document_id"] == doc_id

    with client.stream(
        "POST",
        "/api/v1/query",
        json={"question": "ECONNRESET?", "collection": "docs", "stream": True},
    ) as stream:
        text = "".join(stream.iter_text())
    events = [line.split(": ", 1)[1] for line in text.splitlines() if line.startswith("event: ")]
    assert events[0] == "retrieval" and events[-1] == "answer" and "delta" in events

    deleted = client.delete(f"/api/v1/collections/docs/documents/{doc_id}").json()
    assert deleted["chunks_removed"] == len(chunks)
    assert (
        client.post("/api/v1/retrieval", json={"query": "ECONNRESET", "collection": "docs"}).json()[
            "hits"
        ]
        == []
    )
    assert client.delete("/api/v1/collections/docs").status_code == 204
    assert client.get("/api/v1/collections/docs").status_code == 404
    metrics = client.get("/api/v1/metrics").json()["routes"]
    assert "POST /api/v1/retrieval" in metrics


def test_background_ingestion_job(client: TestClient) -> None:
    client.post("/api/v1/collections", json={"name": "docs"})
    response = client.post(
        "/api/v1/ingestion",
        data={"collection": "docs"},
        files=[("files", ("a.txt", b"text", "text/plain"))],
    )
    assert response.status_code == 202
    # The job runs on the ingestion queue's worker thread.
    for _ in range(500):
        job = client.get(f"/api/v1/ingestion/{response.json()['id']}").json()
        if job["status"] in ("completed", "failed"):
            break
        time.sleep(0.01)
    assert job["status"] == "completed"


def test_error_envelopes(client: TestClient) -> None:
    missing = client.post("/api/v1/retrieval", json={"query": "x", "collection": "nope"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "collection_not_found"
    assert missing.json()["error"]["request_id"]
    invalid = client.post("/api/v1/retrieval", json={"query": "", "collection": "docs"})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "invalid_request"
    extra = client.post(
        "/api/v1/retrieval", json={"query": "x", "collection": "docs", "unknown": 1}
    )
    assert extra.status_code == 422
    bad_name = client.post("/api/v1/collections", json={"name": "../etc"})
    assert bad_name.status_code == 400
    assert "Traceback" not in bad_name.text


def test_upload_limits_and_validation(tmp_path: Path) -> None:
    for client in client_for(tmp_path, max_upload_bytes=50, max_upload_files=1):
        client.post("/api/v1/collections", json={"name": "docs"})
        big = client.post(
            "/api/v1/ingestion",
            data={"collection": "docs"},
            files=[("files", ("a.txt", b"x" * 51, "text/plain"))],
        )
        assert big.status_code == 413
        two = client.post(
            "/api/v1/ingestion",
            data={"collection": "docs"},
            files=[
                ("files", ("a.txt", b"x", "text/plain")),
                ("files", ("b.txt", b"y", "text/plain")),
            ],
        )
        assert two.status_code == 400
        nested = client.post(
            "/api/v1/ingestion",
            data={"collection": "docs", "metadata": '{"a": {"b": 1}}'},
            files=[("files", ("a.txt", b"x", "text/plain"))],
        )
        assert nested.status_code == 400


def test_authentication_and_collection_scopes(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["docs"]},
    ]
    for client in client_for(tmp_path, api_keys=keys):
        assert client.get("/api/v1/health").status_code == 200  # liveness stays open
        unauthenticated = client.get("/api/v1/collections")
        assert (
            unauthenticated.status_code == 401
            and unauthenticated.headers["www-authenticate"] == "Bearer"
        )
        assert (
            client.get("/api/v1/collections", headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )
        admin = {"Authorization": "Bearer admin-key"}
        reader = {"X-API-Key": "reader-key"}
        assert (
            client.post("/api/v1/collections", json={"name": "docs"}, headers=admin).status_code
            == 201
        )
        assert (
            client.post("/api/v1/collections", json={"name": "secret"}, headers=admin).status_code
            == 201
        )
        listed = client.get("/api/v1/collections", headers=reader).json()["items"]
        assert [c["name"] for c in listed] == ["docs"]
        denied = client.post(
            "/api/v1/retrieval", json={"query": "x", "collection": "secret"}, headers=reader
        )
        assert denied.status_code == 403
        assert (
            client.post(
                "/api/v1/retrieval", json={"query": "x", "collection": "docs"}, headers=reader
            ).status_code
            == 200
        )


def test_rate_limit(tmp_path: Path) -> None:
    for client in client_for(tmp_path, rate_limit_per_minute=2):
        codes = [client.get("/api/v1/models").status_code for _ in range(3)]
        assert codes == [200, 200, 429]


def test_refuses_public_bind_without_auth(tmp_path: Path) -> None:
    from rag_engine.core.errors import ConfigurationError

    rag = make_engine(tmp_path)
    settings = rag.settings.model_copy(
        update={"api": rag.settings.api.model_copy(update={"host": "0.0.0.0"})}
    )
    with pytest.raises(ConfigurationError):
        create_app(settings, engine=rag)
    rag.close()


def test_openapi_lists_the_retrieval_and_query_paths(client: TestClient) -> None:
    paths = set(client.get("/openapi.json").json()["paths"])
    assert "/api/v1/retrieval" in paths and "/api/v1/query" in paths


def test_ingestion_into_a_missing_collection_is_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ingestion?wait=true",
        data={"collection": "missing"},
        files=[("files", ("errors.md", DOC, "text/markdown"))],
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "collection_not_found"
