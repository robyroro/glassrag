"""Client over httpx.MockTransport: headers, retries, errors, paging, waiting, streaming."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from helpers import FakeGenerator, make_engine
from rag_engine.client._sync import Client
from rag_engine.client.errors import ApiError, StreamError, TransportError, WaitTimeoutError
from rag_engine.engine import IngestionSource

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
}


def job(status: str) -> dict[str, Any]:
    return {
        "id": "j1",
        "collection": "h",
        "status": status,
        "total": 1,
        "processed": 1 if status == "completed" else 0,
        "items": [],
        "created_at": "t",
        "updated_at": "t",
    }


def page(items: list[Any], next_offset: int | None = None, offset: int = 0) -> dict[str, Any]:
    return {"items": items, "limit": 500, "offset": offset, "next_offset": next_offset}


Handler = Callable[[httpx.Request], httpx.Response]


def make(handler: Handler, **options: Any) -> tuple[Client, list[httpx.Request], list[float]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()  # keep the body: files opened from paths close after the request
        requests.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record), base_url="http://rag.test")
    client = Client(http_client=http, **options)
    sleeps: list[float] = []
    client._sleep = sleeps.append
    return client, requests, sleeps


def test_requests_carry_auth_and_a_request_id() -> None:
    client, requests, _ = make(
        lambda r: httpx.Response(200, json=page([COLLECTION])), api_key="secret"
    )
    result = client.collections.list()
    assert result.items[0].name == "h"
    sent = requests[0]
    assert sent.url.path == "/api/v1/collections" and sent.url.params["limit"] == "100"
    assert sent.headers["Authorization"] == "Bearer secret"
    assert len(sent.headers["X-Request-ID"]) == 32


def test_errors_carry_the_envelope() -> None:
    client, _, _ = make(
        lambda r: httpx.Response(
            404,
            json={"error": {"code": "collection_not_found", "message": "no", "request_id": "r9"}},
        )
    )
    with pytest.raises(ApiError) as caught:
        client.collections.get("x")
    assert (caught.value.status, caught.value.code, caught.value.request_id) == (
        404,
        "collection_not_found",
        "r9",
    )


def test_reads_are_retried_and_writes_are_not() -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, json=COLLECTION)])
    client, requests, sleeps = make(lambda r: next(answers))
    assert client.collections.get("h").name == "h"
    assert len(requests) == 2 and sleeps == [0.5]

    client, requests, sleeps = make(lambda r: httpx.Response(503))
    with pytest.raises(ApiError):
        client.collections.create("h")
    assert len(requests) == 1 and sleeps == []

    limited = iter(
        [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json=COLLECTION)]
    )
    client, _, sleeps = make(lambda r: next(limited))
    client.collections.get("h")
    assert sleeps == [2.0]


def test_unreachable_server_raises_transport_error_after_retries() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client, requests, sleeps = make(refuse)
    with pytest.raises(TransportError) as caught:
        client.health()
    assert len(requests) == 3 and sleeps == [0.5, 1.0]
    assert caught.value.request_id is not None
    assert isinstance(caught.value.__cause__, httpx.ConnectError)


def test_readiness_503_is_a_result() -> None:
    client, requests, _ = make(
        lambda r: httpx.Response(
            503, json={"status": "unavailable", "checks": {"vector_store": False}}
        )
    )
    assert client.ready().status == "unavailable" and len(requests) == 1


def test_iter_follows_next_offset() -> None:
    def pages(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        if offset == 0:
            return httpx.Response(200, json=page([COLLECTION, COLLECTION], next_offset=2))
        return httpx.Response(200, json=page([COLLECTION], offset=2))

    client, requests, _ = make(pages)
    assert len(list(client.collections.iter())) == 3
    assert [r.url.params["limit"] for r in requests] == ["500", "500"]


def test_upload_sends_files_and_closes_what_it_opened(tmp_path: Path) -> None:
    path = tmp_path / "errors.md"
    path.write_text("# Errors\n")
    client, requests, _ = make(lambda r: httpx.Response(202, json=job("queued")))
    result = client.ingestion.upload("h", [path, ("b.md", b"# B")], metadata={"team": "net"})
    assert result.status == "queued"
    body = requests[0].content.decode()
    assert 'name="collection"' in body and 'filename="errors.md"' in body
    assert 'filename="b.md"' in body and '{"team": "net"}' in body


def test_wait_polls_until_the_job_ends_or_time_runs_out() -> None:
    states = iter([job("running"), job("running"), job("completed")])
    client, _, sleeps = make(lambda r: httpx.Response(200, json=next(states)))
    assert client.ingestion.wait("j1", interval=0.25).status == "completed"
    assert sleeps == [0.25, 0.25]

    client, _, _ = make(lambda r: httpx.Response(200, json=job("running")))
    now = iter([0.0, 0.0, 5.0, 11.0])
    client._clock = lambda: next(now)
    with pytest.raises(WaitTimeoutError) as caught:
        client.ingestion.wait("j1", timeout=10)
    assert caught.value.last.status == "running"


def test_waiting_for_a_run_by_id_needs_its_collection() -> None:
    client, _, _ = make(lambda r: httpx.Response(500))
    with pytest.raises(ValueError, match="collection="):
        client.evaluation.wait("r1")


@pytest.fixture(scope="module")
def sse_body(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A real stream from the offline engine, encoded as the API encodes it."""
    rag = make_engine(tmp_path_factory.mktemp("sse"), generator=FakeGenerator("Reset [1]."))
    rag.create_collection("docs")
    text = b"# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"
    rag.ingest_sources("docs", [IngestionSource(data=text, filename="errors.md")])
    events = list(rag.stream_query("What does ECONNRESET mean?", "docs"))
    rag.close()
    parts = []
    for event in events:
        data = event.data if isinstance(event.data, str) else event.data.model_dump(mode="json")
        parts.append(f"event: {event.type}\ndata: {json.dumps(data)}\n\n")
    return "".join(parts)


class Chunks(httpx.SyncByteStream):
    def __init__(self, body: str, size: int = 7) -> None:
        self.parts = [body[i : i + size].encode() for i in range(0, len(body), size)]
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        yield from self.parts

    def close(self) -> None:
        self.closed = True


def test_stream_yields_events_and_the_answer(sse_body: str) -> None:
    stream_body = Chunks(sse_body)
    client, requests, _ = make(
        lambda r: httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=stream_body
        )
    )
    with client.query_stream("What does ECONNRESET mean?", "docs", top_k=3) as stream:
        kinds = [event.type for event in stream]
    assert kinds[:2] == ["retrieval", "context"] and kinds[-1] == "answer"
    assert stream.answer is not None and stream.answer.text == "Reset [1]."
    assert json.loads(requests[0].content)["stream"] is True
    assert stream_body.closed


def test_leaving_a_stream_early_closes_it(sse_body: str) -> None:
    stream_body = Chunks(sse_body)
    client, _, _ = make(lambda r: httpx.Response(200, stream=stream_body))
    with client.query_stream("q", "docs") as stream:
        for event in stream:
            if event.type == "retrieval":
                break
    assert stream_body.closed and stream.answer is None


def test_stream_errors(sse_body: str) -> None:
    cut = sse_body[: sse_body.index("event: answer")]
    failing = cut + 'event: error\ndata: {"code": "generation_error", "message": "boom"}\n\n'
    client, _, _ = make(lambda r: httpx.Response(200, stream=Chunks(failing)))
    with pytest.raises(StreamError) as caught, client.query_stream("q", "docs") as stream:
        list(stream)
    assert caught.value.code == "generation_error" and caught.value.text == "Reset [1]."

    client, _, _ = make(lambda r: httpx.Response(200, stream=Chunks(cut)))
    with (
        pytest.raises(StreamError, match="before the final answer"),
        client.query_stream("q", "docs") as stream,
    ):
        list(stream)

    client, _, _ = make(
        lambda r: httpx.Response(
            503, json={"error": {"code": "configuration_error", "message": "no model"}}
        )
    )
    with pytest.raises(ApiError) as refused, client.query_stream("q", "docs"):
        pass
    assert refused.value.code == "configuration_error"


def test_owned_connections_close_and_injected_ones_stay_open() -> None:
    owned = Client("http://rag.test")
    with owned:
        pass
    assert owned._http.is_closed
    http = httpx.Client(base_url="http://rag.test")
    with Client(http_client=http):
        pass
    assert not http.is_closed
    http.close()


def test_usage_and_retry_after_on_503() -> None:
    body = {
        "key": "k",
        "day": "2026-12-04",
        "resets_at": "2026-12-05T00:00:00+00:00",
        "limits": {
            "rate_limit_per_minute": 60,
            "max_concurrent_requests": 0,
            "queries_per_day": 100,
            "upload_bytes_per_day": None,
        },
        "used": {"queries": 3, "upload_bytes": 0},
    }
    responses = iter(
        [httpx.Response(503, headers={"Retry-After": "4"}), httpx.Response(200, json=body)]
    )
    client, requests, sleeps = make(lambda r: next(responses))
    usage = client.usage()
    assert requests[-1].url.path == "/api/v1/usage"
    assert usage.limits.queries_per_day == 100 and usage.used["queries"] == 3
    assert sleeps == [4.0]
