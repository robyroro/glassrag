"""Client errors, API-only models, headers, retry delays and error mapping."""

from __future__ import annotations

import httpx
import pytest

from rag_engine.client._transport import (
    default_headers,
    error_from_response,
    retry_delay,
    should_retry_status,
)
from rag_engine.client.errors import ApiError, ClientError, StreamError, TransportError
from rag_engine.client.models import IngestionJob, ModelInfo, Page
from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import CollectionInfo

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
    "document_count": 1,
    "chunk_count": 2,
}


def test_headers_carry_the_key_from_the_argument_or_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RAG_ENGINE_API_KEY", raising=False)
    assert "Authorization" not in default_headers(None, None)
    assert default_headers("k1", {"X-Extra": "1"})["Authorization"] == "Bearer k1"
    assert default_headers("k1", {"X-Extra": "1"})["X-Extra"] == "1"
    monkeypatch.setenv("RAG_ENGINE_API_KEY", "from-env")
    assert default_headers(None, None)["Authorization"] == "Bearer from-env"
    assert default_headers("explicit", None)["Authorization"] == "Bearer explicit"
    assert default_headers(None, None)["User-Agent"].startswith("rag-engine-client/")


def test_retry_rules() -> None:
    assert [should_retry_status(s) for s in (429, 500, 502, 503, 504, 404)] == [
        True,
        False,
        True,
        True,
        True,
        False,
    ]
    assert [retry_delay(n, None) for n in range(4)] == [0.5, 1.0, 2.0, 4.0]
    limited = httpx.Response(429, headers={"Retry-After": "3"})
    assert retry_delay(0, limited) == 3.0
    assert retry_delay(0, httpx.Response(429, headers={"Retry-After": "100"})) == 30.0
    assert retry_delay(1, httpx.Response(429, headers={"Retry-After": "soon"})) == 1.0
    assert retry_delay(0, httpx.Response(503, headers={"Retry-After": "3"})) == 3.0
    assert retry_delay(0, httpx.Response(502, headers={"Retry-After": "3"})) == 0.5


def test_error_envelope_becomes_an_api_error() -> None:
    response = httpx.Response(
        422,
        json={
            "error": {
                "code": "eval_set_rejected",
                "message": "the evaluation set was rejected",
                "request_id": "from-body",
                "details": [{"line": 2, "message": "question must not be blank"}],
            }
        },
        headers={"X-Request-ID": "from-header"},
    )
    error = error_from_response(response, "sent")
    assert (error.status, error.code, error.request_id) == (422, "eval_set_rejected", "from-body")
    assert error.details == [{"line": 2, "message": "question must not be blank"}]
    assert (
        str(error) == "422 eval_set_rejected: the evaluation set was rejected (request from-body)"
    )


def test_a_body_without_the_envelope_is_an_http_error() -> None:
    response = httpx.Response(502, text="<html>bad gateway</html>", headers={"X-Request-ID": "h"})
    error = error_from_response(response, "sent")
    assert (error.status, error.code, error.request_id) == (502, "http_error", "h")
    assert error.message == "the server answered 502 Bad Gateway"
    assert error_from_response(httpx.Response(500, text="x"), "sent").request_id == "sent"


def test_error_hierarchy() -> None:
    assert issubclass(ApiError, ClientError) and issubclass(ClientError, RagEngineError)
    assert issubclass(StreamError, ApiError) and issubclass(TransportError, ClientError)
    stream = StreamError("stream_incomplete", "ended early", request_id="r", text="par")
    assert (stream.status, stream.code, stream.text, stream.retrieval) == (
        200,
        "stream_incomplete",
        "par",
        None,
    )


def test_api_models_ignore_unknown_fields_when_asked() -> None:
    page = Page[CollectionInfo].model_validate(
        {"items": [COLLECTION | {"new": 1}], "limit": 1, "offset": 0, "next_offset": 1, "x": 2},
        extra="ignore",
    )
    assert page.items[0].name == "h" and page.next_offset == 1
    job = IngestionJob.model_validate(
        {
            "id": "j",
            "collection": "h",
            "status": "completed",
            "total": 0,
            "processed": 0,
            "items": [],
            "created_at": "t",
            "updated_at": "t",
        },
        extra="ignore",
    )
    assert job.status == "completed"
    info = ModelInfo.model_validate(
        {
            "embedding": {"provider": "hashing", "model": "m", "dimension": 256},
            "reranker": None,
            "generation": {"provider": "fake", "model": "f", "remote": False},
        }
    )
    assert info.generation is not None and info.generation.remote is False
