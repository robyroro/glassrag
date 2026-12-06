"""Both clients against the real FastAPI app in process, with the offline test engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.client._async import AsyncClient
from rag_engine.client._sync import Client
from rag_engine.client.errors import ApiError
from rag_engine.config import ApiSettings

DOCS = {
    "errors.md": b"# Errors\n\nECONNRESET means the peer reset the TCP connection.\n",
    "timeouts.md": b"# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n",
}
SET = "\n".join(
    json.dumps(item)
    for item in [
        {
            "id": "reset",
            "question": "What does ECONNRESET mean?",
            "relevant": ["errors.md"],
            "answers": ["the peer reset the connection"],
        },
        {
            "id": "timeout",
            "question": "What does ETIMEDOUT mean?",
            "relevant": {"timeouts.md": 1, "gone.md": 2},
        },
    ]
).encode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def app_for(tmp_path: Path, **api: Any) -> tuple[FastAPI, RAGEngine]:
    rag = make_engine(tmp_path, generator=FakeGenerator("Reset [1]."))
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    return create_app(settings, engine=rag), rag


def test_sync_client_end_to_end(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    path = tmp_path / "errors.md"
    path.write_bytes(DOCS["errors.md"])
    with TestClient(app) as http, Client(http_client=http) as client:
        assert client.health().status == "ok"
        assert client.ready().status == "ready"
        models = client.models()
        assert models.generation is not None and models.generation.model == "fake-model"

        client.collections.create("docs")
        job = client.ingestion.upload(
            "docs",
            [path, ("timeouts.md", DOCS["timeouts.md"])],
            metadata={"team": "net"},
            wait=True,
        )
        assert job.status == "completed"
        assert [item.status for item in job.items] == ["indexed", "indexed"]
        assert client.ingestion.wait(job).status == "completed"
        documents = list(client.documents.iter("docs"))
        assert {d.source_key for d in documents} == {"errors.md", "timeouts.md"}
        assert documents[0].metadata["team"] == "net"
        assert client.documents.chunks("docs", documents[0].id)

        result = client.retrieve("What does ECONNRESET mean?", "docs", top_k=2, mode="sparse")
        assert result.hits and result.trace.mode == "sparse"
        multi = client.retrieve("What does ECONNRESET mean?", "docs", multi_step=True)
        assert any(stage.name == "multi_step" for stage in multi.trace.stages)
        answer = client.query("What does ECONNRESET mean?", "docs", multi_step=False)
        assert all(stage.name != "multi_step" for stage in answer.retrieval.trace.stages)
        graphed = client.retrieve("What does ECONNRESET mean?", "docs", graph=True)
        assert any(stage.name == "graph" for stage in graphed.trace.stages)
        answer = client.query("What does ECONNRESET mean?", "docs", graph=False)
        assert all(stage.name != "graph" for stage in answer.retrieval.trace.stages)
        assert answer.answerability is None
        checked = client.query("What does ECONNRESET mean?", "docs", answerability_check=True)
        assert checked.answerability is not None and checked.answerability.answerable
        answer = client.query("What does ECONNRESET mean?", "docs")
        assert answer.text == "Reset [1]." and answer.citations
        with client.query_stream("What does ECONNRESET mean?", "docs") as stream:
            kinds = [event.type for event in stream]
        assert kinds[:2] == ["retrieval", "context"] and kinds[-1] == "answer"
        assert stream.answer is not None and stream.answer.text == "Reset [1]."

        created = client.evaluation.upload_set(
            "docs", "smoke", ("smoke.jsonl", SET), description="two questions"
        )
        assert created.item_count == 2
        assert [m.source_key for m in created.missing_documents] == ["gone.md"]
        first = client.evaluation.wait(
            client.evaluation.start_run("docs", created.id, mode="sparse")
        )
        second = client.evaluation.wait(
            client.evaluation.start_run("docs", created.id, mode="dense", answers=True)
        )
        assert first.status == second.status == "completed"
        assert second.aggregates is not None and second.aggregates.answers is not None
        assert second.aggregates.answers.scored_answers == 1

        page = client.evaluation.results("docs", second.id, sort="ndcg@10")
        assert page.total == 2 and all(item.error is None for item in page.items)
        assert len(list(client.evaluation.iter_results("docs", second.id))) == 2
        comparison = client.evaluation.compare("docs", first.id, second.id)
        assert {change.field for change in comparison.parameter_changes} >= {"mode", "answers"}
        assert [s.id for s in client.evaluation.iter_sets("docs")] == [created.id]
        assert client.evaluation.get_set("docs", created.id).items[0].id == "reset"
        assert client.evaluation.list_runs("docs", created.id).items[0].id == second.id

        client.evaluation.delete_run("docs", first.id)
        client.evaluation.delete_set("docs", created.id)
        deleted = client.documents.delete("docs", documents[0].id)
        assert deleted.chunks_removed >= 1
        client.collections.delete("docs")
        with pytest.raises(ApiError) as caught:
            client.collections.get("docs")
        assert (caught.value.status, caught.value.code) == (404, "collection_not_found")
        assert caught.value.request_id
    rag.close()


def test_keys_are_sent_and_refusals_are_api_errors(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    app, rag = app_for(tmp_path, api_keys=keys)
    with TestClient(app) as http:
        with pytest.raises(ApiError) as missing:
            Client(http_client=http, api_key="").collections.list()
        assert missing.value.status == 401
        Client(http_client=http, api_key="admin-key").collections.create("docs")
        with pytest.raises(ApiError) as forbidden:
            Client(http_client=http, api_key="reader-key").documents.list("docs")
        assert forbidden.value.status == 403
    rag.close()


@pytest.mark.anyio
async def test_async_client_end_to_end(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://rag.test") as http,
        AsyncClient(http_client=http) as client,
    ):
        await client.collections.create("docs")
        job = await client.ingestion.upload(
            "docs", [("errors.md", DOCS["errors.md"]), ("timeouts.md", DOCS["timeouts.md"])]
        )
        assert (await client.ingestion.wait(job, interval=0.05)).status == "completed"
        answer = await client.query("What does ECONNRESET mean?", "docs")
        assert answer.text == "Reset [1]."
        multi = await client.retrieve("ECONNRESET", "docs", multi_step=True)
        assert any(stage.name == "multi_step" for stage in multi.trace.stages)
        graphed = await client.query("ECONNRESET", "docs", graph=True)
        assert any(stage.name == "graph" for stage in graphed.retrieval.trace.stages)
        checked = await client.query("ECONNRESET", "docs", answerability_check=True)
        assert checked.answerability is not None
        async with client.query_stream("What does ECONNRESET mean?", "docs") as stream:
            kinds = [event.type async for event in stream]
        assert kinds[-1] == "answer" and stream.answer is not None

        created = await client.evaluation.upload_set("docs", "smoke", ("smoke.jsonl", SET))
        run = await client.evaluation.wait(
            await client.evaluation.start_run("docs", created.id), interval=0.05
        )
        assert run.status == "completed"
        assert len([r async for r in client.evaluation.iter_results("docs", run.id)]) == 2
        assert [c.name async for c in client.collections.iter()] == ["docs"]
    rag.close()


def test_sync_document_management(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    with TestClient(app) as http, Client(http_client=http) as client:
        client.collections.create("docs")
        client.ingestion.upload("docs", list(DOCS.items()), metadata={"team": "net"}, wait=True)
        ids = {d.source_key: d.id for d in client.documents.iter("docs")}
        assert [d.id for d in client.documents.list("docs", query="ERRORS").items] == [
            ids["errors.md"]
        ]
        assert [d.id for d in client.documents.iter("docs", query="timeouts")] == [
            ids["timeouts.md"]
        ]
        one = client.documents.update_metadata(
            "docs", ids["errors.md"], set={"owner": "kim"}, remove=["team"]
        )
        assert one.metadata.get("owner") == "kim" and "team" not in one.metadata
        many = client.documents.update_metadata_many(
            "docs", [*ids.values(), "nope"], set={"tier": 1}
        )
        assert [d.id for d in many.updated] == list(ids.values()) and many.missing == ("nope",)
        hits = client.retrieve("ECONNRESET", "docs", filters={"owner": "kim"}).hits
        assert {h.chunk.metadata.document_id for h in hits} == {ids["errors.md"]}
        with pytest.raises(ApiError) as caught:
            client.documents.update_metadata("docs", ids["errors.md"])
        assert (caught.value.status, caught.value.code) == (400, "invalid_input")
        report = client.documents.delete_many("docs", [ids["errors.md"], "nope"])
        assert [d.document_id for d in report.deleted] == [ids["errors.md"]]
        assert report.missing == ("nope",)
    rag.close()


@pytest.mark.anyio
async def test_async_document_management(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://rag.test") as http,
        AsyncClient(http_client=http) as client,
    ):
        await client.collections.create("docs")
        job = await client.ingestion.upload("docs", list(DOCS.items()))
        await client.ingestion.wait(job, interval=0.05)
        ids = {d.source_key: d.id async for d in client.documents.iter("docs")}
        page = await client.documents.list("docs", query="errors")
        assert [d.id for d in page.items] == [ids["errors.md"]]
        one = await client.documents.update_metadata("docs", ids["errors.md"], set={"a": True})
        assert one.metadata["a"] is True
        many = await client.documents.update_metadata_many("docs", list(ids.values()), remove=["a"])
        assert all("a" not in d.metadata for d in many.updated)
        report = await client.documents.delete_many("docs", list(ids.values()))
        assert len(report.deleted) == 2 and report.missing == ()
    rag.close()
