"""AsyncClient: same surface as Client, same rules, over httpx.AsyncClient."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from rag_engine.client import _async as aio
from rag_engine.client import _sync as sync
from rag_engine.client.errors import ApiError, WaitTimeoutError

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
}
PAIRS = [
    (sync.Client, aio.AsyncClient),
    (sync.Collections, aio.Collections),
    (sync.Documents, aio.Documents),
    (sync.Ingestion, aio.Ingestion),
    (sync.Evaluation, aio.Evaluation),
]
RENAMED = {"close": "aclose"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _public(cls: type) -> dict[str, inspect.Signature]:
    return {
        name: inspect.signature(member)
        for name, member in vars(cls).items()
        if callable(member) and not name.startswith("_")
    }


def _shape(signature: inspect.Signature) -> list[tuple[str, Any, Any]]:
    return [(p.name, p.kind, p.default) for p in signature.parameters.values()]


@pytest.mark.parametrize(("sync_cls", "async_cls"), PAIRS)
def test_the_two_clients_have_the_same_surface(sync_cls: type, async_cls: type) -> None:
    sync_methods, async_methods = _public(sync_cls), _public(async_cls)
    assert {RENAMED.get(name, name) for name in sync_methods} == set(async_methods)
    for name, signature in sync_methods.items():
        assert _shape(signature) == _shape(async_methods[RENAMED.get(name, name)]), name


def make(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[aio.AsyncClient, list[httpx.Request], list[float]]:
    requests: list[httpx.Request] = []

    async def record(request: httpx.Request) -> httpx.Response:
        await request.aread()
        requests.append(request)
        return handler(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(record), base_url="http://rag.test")
    client = aio.AsyncClient(http_client=http)
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    client._sleep = sleep
    return client, requests, sleeps


@pytest.mark.anyio
async def test_requests_retries_and_errors() -> None:
    answers = iter([httpx.Response(502), httpx.Response(200, json=COLLECTION)])
    client, requests, sleeps = make(lambda r: next(answers))
    assert (await client.collections.get("h")).name == "h"
    assert len(requests) == 2 and sleeps == [0.5]
    assert len(requests[0].headers["X-Request-ID"]) == 32

    client, _, _ = make(
        lambda r: httpx.Response(
            409, json={"error": {"code": "evaluation_busy", "message": "busy"}}
        )
    )
    with pytest.raises(ApiError) as caught:
        await client.evaluation.start_run("h", "s1", mode="dense")
    assert caught.value.code == "evaluation_busy"


@pytest.mark.anyio
async def test_iter_and_wait() -> None:
    def pages(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        next_offset = 1 if offset == 0 else None
        body = {"items": [COLLECTION], "limit": 500, "offset": offset, "next_offset": next_offset}
        return httpx.Response(200, json=body)

    client, _, _ = make(pages)
    assert [c.name async for c in client.collections.iter()] == ["h", "h"]

    running = {
        "id": "j1",
        "collection": "h",
        "status": "running",
        "total": 1,
        "processed": 0,
        "items": [],
        "created_at": "t",
        "updated_at": "t",
    }
    client, _, sleeps = make(lambda r: httpx.Response(200, json=running))
    now = iter([0.0, 1.0, 3.0])
    client._clock = lambda: next(now)
    with pytest.raises(WaitTimeoutError):
        await client.ingestion.wait("j1", timeout=2, interval=0.5)
    assert sleeps == [0.5]


class Chunks(httpx.AsyncByteStream):
    def __init__(self, body: str) -> None:
        self.parts = [body[i : i + 5].encode() for i in range(0, len(body), 5)]
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self.parts:
            yield part

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.anyio
async def test_stream_and_early_exit() -> None:
    body = 'event: delta\ndata: "Re"\n\nevent: delta\ndata: "set"\n\n'
    stream_body = Chunks(body)
    client, _, _ = make(lambda r: httpx.Response(200, stream=stream_body))
    async with client.query_stream("q", "docs") as stream:
        async for event in stream:
            assert event.type == "delta"
            break
    assert stream_body.closed and stream.answer is None


@pytest.mark.anyio
async def test_owned_connections_close() -> None:
    owned = aio.AsyncClient("http://rag.test")
    async with owned:
        pass
    assert owned._http.is_closed
