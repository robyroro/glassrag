"""Per-document access control over HTTP: every route, with a restricted and an unrestricted key."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

BASE = "/api/v1/collections/docs"
ADMIN = {"X-API-Key": "admin-key"}
LEGAL = {"X-API-Key": "legal-key"}
HR = {"X-API-Key": "hr-key"}
DOCS = {
    "public.md": (b"# Holidays\n\nThe office closes for the winter holidays.", []),
    "legal.md": (b"# Contracts\n\nThe winter holidays clause covers closures.", ["legal"]),
    "hr.md": (b"# Salaries\n\nSalary reviews happen before the winter holidays.", ["hr"]),
}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    rag = make_engine(tmp_path, generator=FakeGenerator())
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "legal", "sha256": hash_key("legal-key"), "groups": ["legal"]},
        {"name": "hr", "sha256": hash_key("hr-key"), "groups": ["hr"]},
    ]
    api = ApiSettings.model_validate({**rag.settings.api.model_dump(), "api_keys": keys})
    settings = rag.settings.model_copy(update={"api": api})
    with TestClient(create_app(settings, engine=rag)) as test_client:
        assert test_client.post(
            "/api/v1/collections", json={"name": "docs"}, headers=ADMIN
        ).is_success
        for name, (data, groups) in DOCS.items():
            response = upload(test_client, name, data, ADMIN, groups)
            assert response.status_code == 200, response.text
            assert response.json()["items"][0]["status"] == "indexed"
        yield test_client
    rag.close()


def upload(
    client: TestClient,
    name: str,
    data: bytes,
    headers: dict[str, str],
    groups: list[str] | None = None,
) -> httpx.Response:
    form = {"collection": "docs"}
    if groups is not None:
        form["access_groups"] = json.dumps(groups)
    return client.post(
        "/api/v1/ingestion?wait=true",
        data=form,
        files=[("files", (name, data, "text/markdown"))],
        headers=headers,
    )


def ids(client: TestClient) -> dict[str, str]:
    items = client.get(f"{BASE}/documents", headers=ADMIN).json()["items"]
    return {d["source_key"]: d["id"] for d in items}


def retrieved(client: TestClient, headers: dict[str, str], mode: str) -> set[str]:
    response = client.post(
        "/api/v1/retrieval",
        json={"query": "winter holidays", "collection": "docs", "mode": mode, "top_k": 10},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    titles = {h["chunk"]["metadata"]["document_title"] for h in response.json()["hits"]}
    return titles


@pytest.mark.parametrize("mode", ["dense", "sparse", "hybrid", "auto"])
def test_retrieval(client: TestClient, mode: str) -> None:
    assert retrieved(client, ADMIN, mode) == {"Holidays", "Contracts", "Salaries"}
    assert retrieved(client, LEGAL, mode) == {"Holidays", "Contracts"}
    assert retrieved(client, HR, mode) == {"Holidays", "Salaries"}


def test_query_and_stream(client: TestClient) -> None:
    body = {"question": "When are the winter holidays?", "collection": "docs"}
    answer = client.post("/api/v1/query", json=body, headers=LEGAL).json()
    titles = {h["chunk"]["metadata"]["document_title"] for h in answer["retrieval"]["hits"]}
    assert titles == {"Holidays", "Contracts"}
    stream = client.post("/api/v1/query", json={**body, "stream": True}, headers=HR)
    assert stream.status_code == 200
    assert "Contracts" not in stream.text and "Salaries" in stream.text


def test_documents_list_get_and_chunks(client: TestClient) -> None:
    doc = ids(client)
    listed = client.get(f"{BASE}/documents", headers=LEGAL).json()["items"]
    assert [d["source_key"] for d in listed] == ["legal.md", "public.md"]
    assert listed[0]["access_groups"] == ["legal"] and listed[1]["access_groups"] == []
    assert client.get(f"{BASE}/documents?q=hr", headers=LEGAL).json()["items"] == []
    assert client.get(f"{BASE}/documents/{doc['legal.md']}", headers=LEGAL).status_code == 200
    for path in (f"{BASE}/documents/{doc['hr.md']}", f"{BASE}/documents/{doc['hr.md']}/chunks"):
        response = client.get(path, headers=LEGAL)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "document_not_found"
    assert client.get(f"{BASE}/documents/{doc['hr.md']}/chunks", headers=HR).status_code == 200


def test_delete_and_patch_need_ownership(client: TestClient) -> None:
    doc = ids(client)
    for target in ("hr.md", "public.md"):
        assert client.delete(f"{BASE}/documents/{doc[target]}", headers=LEGAL).status_code == 404
        patched = client.patch(
            f"{BASE}/documents/{doc[target]}", json={"set": {"x": 1}}, headers=LEGAL
        )
        assert patched.status_code == 404
    bulk = client.patch(
        f"{BASE}/documents",
        json={"document_ids": [doc["legal.md"], doc["hr.md"]], "set": {"x": 1}},
        headers=LEGAL,
    ).json()
    assert [d["id"] for d in bulk["updated"]] == [doc["legal.md"]]
    assert bulk["missing"] == [doc["hr.md"]]
    deleted = client.post(
        f"{BASE}/documents/delete",
        json={"document_ids": [doc["legal.md"], doc["hr.md"]]},
        headers=LEGAL,
    ).json()
    assert [d["document_id"] for d in deleted["deleted"]] == [doc["legal.md"]]
    assert deleted["missing"] == [doc["hr.md"]]
    assert client.delete(f"{BASE}/documents/{doc['hr.md']}", headers=ADMIN).status_code == 200


def test_set_access_groups(client: TestClient) -> None:
    doc = ids(client)
    path = f"{BASE}/documents/{doc['public.md']}/access"
    response = client.put(path, json={"access_groups": ["hr"]}, headers=ADMIN)
    assert response.status_code == 200 and response.json()["access_groups"] == ["hr"]
    assert retrieved(client, LEGAL, "hybrid") == {"Contracts"}
    # Valid groups, but a document the key does not own: reported as missing.
    assert client.put(path, json={"access_groups": ["legal"]}, headers=LEGAL).status_code == 404
    own = f"{BASE}/documents/{doc['legal.md']}/access"
    for groups in (["hr"], [], ["legal", "hr"]):
        refused = client.put(own, json={"access_groups": groups}, headers=LEGAL)
        assert refused.status_code == 403, groups
        assert refused.json()["error"]["code"] == "forbidden"
    bad = client.put(own, json={"access_groups": ["no spaces"]}, headers=ADMIN)
    assert bad.status_code == 400
    missing = client.put(f"{BASE}/documents/nope/access", json={"access_groups": []}, headers=ADMIN)
    assert missing.status_code == 404


def test_ingestion(client: TestClient) -> None:
    created = upload(client, "memo.md", b"A legal memo about holidays.", LEGAL)
    item = created.json()["items"][0]
    assert item["status"] == "indexed"
    memo = client.get(f"{BASE}/documents/{item['document_id']}", headers=LEGAL).json()
    assert memo["access_groups"] == ["legal"]
    for groups in (["hr"], []):
        response = upload(client, "x.md", b"x", LEGAL, groups)
        assert response.status_code == 403, groups
    malformed = upload(client, "x.md", b"x", ADMIN)
    assert malformed.status_code == 200
    for raw in ("legal", "{}", "[1]", "not json"):
        response = client.post(
            "/api/v1/ingestion?wait=true",
            data={"collection": "docs", "access_groups": raw},
            files=[("files", ("y.md", b"y", "text/markdown"))],
            headers=ADMIN,
        )
        assert response.status_code == 400, raw
    replaced = upload(client, "hr.md", b"Replaced by legal.", LEGAL)
    failed = replaced.json()["items"][0]
    assert (failed["status"], failed["error_code"]) == ("failed", "forbidden")
    assert (
        client.get(f"{BASE}/documents/{ids(client)['hr.md']}", headers=ADMIN).json()["version"] == 1
    )


def test_collection_and_evaluation_routes_need_an_unrestricted_key(client: TestClient) -> None:
    assert client.post("/api/v1/collections", json={"name": "x"}, headers=LEGAL).status_code == 403
    assert client.delete(BASE, headers=LEGAL).status_code == 403
    assert client.get(f"{BASE}/eval-sets", headers=LEGAL).status_code == 403
    assert client.get(f"{BASE}/eval-sets", headers=ADMIN).status_code == 200
    assert client.get(BASE, headers=LEGAL).status_code == 200
    assert client.get("/api/v1/collections", headers=LEGAL).status_code == 200
