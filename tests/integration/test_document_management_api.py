"""Document management endpoints: metadata patches, bulk delete and search."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

BASE = "/api/v1/collections/docs"
DOCS = {
    "keys.md": b"# Keys\n\nRotate API keys every year.",
    "backups.md": b"# Backups\n\nBackups go to cold storage nightly.",
}


@contextmanager
def serve(tmp_path: Path, **api: Any) -> Iterator[TestClient]:
    rag = make_engine(tmp_path)
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    with TestClient(create_app(settings, engine=rag)) as client:
        yield client
    rag.close()


def seed(client: TestClient, collection: str = "docs", **headers: str) -> dict[str, str]:
    assert client.post("/api/v1/collections", json={"name": collection}, headers=headers).is_success
    response = client.post(
        "/api/v1/ingestion?wait=true",
        data={"collection": collection, "metadata": json.dumps({"team": "ops"})},
        files=[("files", (name, data, "text/markdown")) for name, data in DOCS.items()],
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return {item["source"]: item["document_id"] for item in response.json()["items"]}


def test_patch_one_document(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        ids = seed(client)
        response = client.patch(
            f"{BASE}/documents/{ids['keys.md']}",
            json={"set": {"team": "sec", "reviewed": True}, "remove": []},
        )
        assert response.status_code == 200, response.text
        assert response.json()["metadata"]["team"] == "sec"
        assert response.json()["metadata"]["reviewed"] is True
        found = client.post(
            "/api/v1/retrieval",
            json={"query": "rotate keys", "collection": "docs", "filters": {"team": "sec"}},
        ).json()["hits"]
        assert {h["chunk"]["metadata"]["document_id"] for h in found} == {ids["keys.md"]}


def test_patch_one_missing_document_is_404(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        seed(client)
        response = client.patch(f"{BASE}/documents/nope", json={"set": {"a": 1}})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "document_not_found"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({}, 400, "invalid_input"),
        ({"set": {"a": 1}, "remove": ["a"]}, 400, "invalid_input"),
        ({"set": {"document_id": "x"}}, 400, "invalid_input"),
        ({"set": {"bad key": 1}}, 400, "invalid_input"),
        ({"set": {"a": [1, 2]}}, 422, "invalid_request"),
        ({"set": {"a": 1}, "extra": True}, 422, "invalid_request"),
    ],
)
def test_invalid_patches(tmp_path: Path, body: dict[str, Any], status: int, code: str) -> None:
    with serve(tmp_path) as client:
        ids = seed(client)
        response = client.patch(f"{BASE}/documents/{ids['keys.md']}", json=body)
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == code


def test_bulk_patch_and_missing(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        ids = seed(client)
        response = client.patch(
            f"{BASE}/documents",
            json={"document_ids": [*ids.values(), "nope"], "set": {"q": 4}, "remove": ["team"]},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert [d["id"] for d in body["updated"]] == list(ids.values())
        assert all("team" not in d["metadata"] and d["metadata"]["q"] == 4 for d in body["updated"])
        assert body["missing"] == ["nope"]


def test_bulk_limits(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        seed(client)
        assert (
            client.patch(
                f"{BASE}/documents", json={"document_ids": [], "set": {"a": 1}}
            ).status_code
            == 422
        )
        too_many = [f"d{i}" for i in range(501)]
        assert (
            client.post(f"{BASE}/documents/delete", json={"document_ids": too_many}).status_code
            == 422
        )


def test_bulk_delete(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        ids = seed(client)
        response = client.post(
            f"{BASE}/documents/delete", json={"document_ids": [ids["keys.md"], "nope"]}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert [d["document_id"] for d in body["deleted"]] == [ids["keys.md"]]
        assert body["deleted"][0]["chunks_removed"] >= 1
        assert body["missing"] == ["nope"]
        listed = client.get(f"{BASE}/documents").json()["items"]
        assert [d["id"] for d in listed] == [ids["backups.md"]]


def test_search(tmp_path: Path) -> None:
    with serve(tmp_path) as client:
        ids = seed(client)
        items = client.get(f"{BASE}/documents", params={"q": "KEYS"}).json()["items"]
        assert [d["id"] for d in items] == [ids["keys.md"]]
        assert client.get(f"{BASE}/documents", params={"q": "x" * 201}).status_code == 422


def test_scoped_keys_and_collection_isolation(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    with serve(tmp_path, api_keys=keys) as client:
        admin = {"X-API-Key": "admin-key"}
        ids = seed(client, **admin)
        seed(client, "other", **admin)
        reader = {"X-API-Key": "reader-key"}
        doc = ids["keys.md"]
        requests = [
            ("PATCH", f"/documents/{doc}", {"set": {"a": 1}}),
            ("PATCH", "/documents", {"document_ids": [doc], "set": {"a": 1}}),
            ("POST", "/documents/delete", {"document_ids": [doc]}),
        ]
        for method, path, body in requests:
            denied = client.request(method, BASE + path, json=body, headers=reader)
            assert denied.status_code == 403, (method, path)
        # A document of 'docs' addressed through 'other' is not found there.
        other = "/api/v1/collections/other"
        assert (
            client.patch(
                f"{other}/documents/{doc}", json={"set": {"a": 1}}, headers=reader
            ).status_code
            == 404
        )
        bulk = client.patch(
            f"{other}/documents", json={"document_ids": [doc], "set": {"a": 1}}, headers=reader
        ).json()
        assert bulk == {"updated": [], "missing": [doc]}
        deleted = client.post(
            f"{other}/documents/delete", json={"document_ids": [doc]}, headers=reader
        ).json()
        assert deleted == {"deleted": [], "missing": [doc]}
        metadata = client.get(f"{BASE}/documents/{doc}", headers=admin).json()["metadata"]
        assert metadata["team"] == "ops" and "a" not in metadata
