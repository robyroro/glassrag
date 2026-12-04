"""Server limits: deadline and concurrency middleware, ingestion queue, rate limiter, quotas."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from helpers import TEST_POSTGRES_DSN, make_postgres_store
from rag_engine.api.limits import (
    ConcurrencyLimiter,
    IngestionQueue,
    QueueFullError,
    QuotaExceededError,
    Quotas,
    RequestLimits,
    seconds_until_midnight,
)
from rag_engine.api.security import RateLimiter
from rag_engine.core.errors import PayloadTooLargeError
from rag_engine.storage.metadata import MetadataStore
from rag_engine.storage.sqlite import SQLiteStore

# -- middleware ------------------------------------------------------------------------------


def _app(timeout_s: float, limiter: ConcurrencyLimiter, finished: threading.Event) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        RequestLimits,
        timeout_s=timeout_s,
        prefix="/api",
        exempt=("/api/health",),
        identify=lambda scope: ("caller", 2),
        limiter=limiter,
    )

    @app.get("/api/slow")
    def slow() -> dict[str, str]:
        time.sleep(0.6)
        finished.set()
        return {"status": "late"}

    @app.get("/api/health")
    def health() -> dict[str, str]:
        time.sleep(0.3)
        return {"status": "ok"}

    @app.get("/other")
    def other() -> dict[str, str]:
        time.sleep(0.3)
        return {"status": "ok"}

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        def body() -> Iterator[bytes]:
            for i in range(3):
                yield f"part {i}\n".encode()
                time.sleep(0.2)

        return StreamingResponse(body(), media_type="text/plain")

    @app.get("/api/fast")
    def fast() -> dict[str, str]:
        return {"status": "ok"}

    return app


def test_deadline_answers_504_and_keeps_counting_the_running_work() -> None:
    limiter, finished = ConcurrencyLimiter(), threading.Event()
    with TestClient(_app(0.15, limiter, finished)) as client:
        response = client.get("/api/slow")
        assert response.status_code == 504
        assert response.json()["error"]["code"] == "request_timeout"
        assert not finished.is_set()
        assert limiter.active("caller") == 1  # the worker thread is still running
        assert finished.wait(2)
        deadline = time.monotonic() + 2
        while limiter.active("caller") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert limiter.active("caller") == 0


def test_started_streams_and_exempt_paths_are_not_cut() -> None:
    limiter = ConcurrencyLimiter()
    with TestClient(_app(0.1, limiter, threading.Event())) as client:
        streamed = client.get("/api/stream")
        assert streamed.status_code == 200
        assert streamed.text == "part 0\npart 1\npart 2\n"
        assert client.get("/api/health").status_code == 200
        assert client.get("/other").status_code == 200
        assert limiter.active("caller") == 0


def test_concurrency_limit_refuses_with_retry_after() -> None:
    limiter = ConcurrencyLimiter()
    with TestClient(_app(0, limiter, threading.Event())) as client:
        assert limiter.acquire("caller", 2) and limiter.acquire("caller", 2)
        refused = client.get("/api/fast")
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "too_many_requests"
        assert refused.headers["retry-after"] == "1"
        limiter.release("caller")
        assert client.get("/api/fast").status_code == 200
        assert limiter.active("caller") == 1


def test_concurrency_limiter_counts() -> None:
    limiter = ConcurrencyLimiter()
    assert limiter.acquire("a", 1) and not limiter.acquire("a", 1)
    assert limiter.acquire("b", 0) and limiter.acquire("b", 0)  # 0: unlimited
    limiter.release("a")
    assert limiter.active("a") == 0 and limiter.acquire("a", 1)


# -- rate limiter ----------------------------------------------------------------------------


def test_rate_limiter_per_key_override_and_wait() -> None:
    limiter = RateLimiter(per_minute=2)
    assert limiter.allow("a") and limiter.allow("a") and not limiter.allow("a")
    assert 0 < limiter.wait("a") <= 30.0
    assert limiter.allow("b", per_minute=1) and limiter.wait("b", per_minute=1) > 0
    assert all(limiter.allow("c", per_minute=0) for _ in range(50))  # 0: unlimited
    assert RateLimiter(0).allow("x")


# -- ingestion queue -------------------------------------------------------------------------


def _blocking_queue(**limits: int) -> tuple[IngestionQueue, threading.Event, list[str]]:
    release, dropped = threading.Event(), []
    queue = IngestionQueue(
        workers=1,
        max_jobs=limits.get("max_jobs", 1),
        max_bytes=limits.get("max_bytes", 1000),
        on_dropped=dropped.append,
    )
    return queue, release, dropped


def _wait_running(queue: IngestionQueue) -> None:
    deadline = time.monotonic() + 2
    while queue.stats()["running"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)


def test_queue_refuses_jobs_beyond_its_waiting_limit() -> None:
    queue, release, dropped = _blocking_queue(max_jobs=1)
    ran: list[str] = []
    try:
        queue.submit("running", 10, lambda: (release.wait(2), ran.append("running")))
        _wait_running(queue)
        waiting = queue.submit("waiting", 10, lambda: ran.append("waiting"))
        with pytest.raises(QueueFullError) as refused:
            queue.submit("refused", 10, lambda: ran.append("refused"))
        assert refused.value.retry_after and refused.value.retry_after >= 1
        release.set()
        waiting.result(timeout=2)
        assert ran == ["running", "waiting"] and dropped == []
    finally:
        release.set()
        queue.shutdown(1)


def test_queue_bounds_held_bytes() -> None:
    queue, release, _ = _blocking_queue(max_jobs=5, max_bytes=100)
    try:
        with pytest.raises(PayloadTooLargeError):
            queue.submit("huge", 101, lambda: None)
        queue.submit("a", 60, lambda: release.wait(2))
        _wait_running(queue)
        with pytest.raises(QueueFullError):  # 60 held by the running job + 50 > 100
            queue.submit("b", 50, lambda: None)
        queue.submit("c", 40, lambda: None)
        assert queue.stats()["bytes"] == 100
    finally:
        release.set()
        queue.shutdown(1)


def test_queue_shutdown_drops_waiting_jobs() -> None:
    queue, release, dropped = _blocking_queue(max_jobs=3)
    queue.submit("running", 1, lambda: release.wait(2))
    _wait_running(queue)
    waiting = queue.submit("waiting", 1, lambda: None)
    threading.Timer(0.2, release.set).start()
    queue.shutdown(2)
    assert dropped == ["waiting"]
    with pytest.raises(QueueFullError):
        waiting.result(timeout=1)
    with pytest.raises(QueueFullError, match="shutting down"):
        queue.submit("late", 1, lambda: None)


# -- quotas ----------------------------------------------------------------------------------


STORES = [
    pytest.param("sqlite", id="sqlite"),
    pytest.param(
        "postgres",
        id="postgres",
        marks=pytest.mark.skipif(TEST_POSTGRES_DSN is None, reason="needs PostgreSQL"),
    ),
]


@pytest.fixture(params=STORES)
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[MetadataStore]:
    opened: MetadataStore = (
        SQLiteStore(tmp_path / "m.sqlite3") if request.param == "sqlite" else make_postgres_store()
    )
    try:
        yield opened
    finally:
        opened.close()


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def test_charge_usage_is_bounded_and_refusals_change_nothing(store: MetadataStore) -> None:
    assert store.charge_usage("k", "2026-12-04", "queries", 2, 3) == 2
    assert store.charge_usage("k", "2026-12-04", "queries", 2, 3) is None
    assert store.charge_usage("k", "2026-12-04", "queries", 1, 3) == 3
    assert store.charge_usage("k", "2026-12-04", "upload_bytes", 10, 100) == 10
    assert store.charge_usage("other", "2026-12-04", "queries", 1, 1) == 1
    assert store.usage_for("k", "2026-12-04") == {"queries": 3, "upload_bytes": 10}
    assert store.usage_for("k", "2026-12-05") == {}


def test_charge_usage_prunes_old_days(store: MetadataStore) -> None:
    store.charge_usage("k", "2026-10-01", "queries", 1, 5)
    store.charge_usage("k", "2026-12-03", "queries", 1, 5)
    store.charge_usage("k", "2026-12-04", "queries", 1, 5, prune_before="2026-11-03")
    assert store.usage_for("k", "2026-10-01") == {}
    assert store.usage_for("k", "2026-12-03") == {"queries": 1}


def test_quotas_charge_refund_and_reset_at_midnight(store: MetadataStore) -> None:
    clock = Clock(datetime(2026, 12, 4, 23, 59, 30, tzinfo=UTC))
    quotas = Quotas(store, clock)
    quotas.charge("k", "queries", 1, 2)
    quotas.charge("k", "queries", 1, 2)
    with pytest.raises(QuotaExceededError) as exceeded:
        quotas.charge("k", "queries", 1, 2)
    assert exceeded.value.retry_after == 30
    assert "2 of 2 used" in str(exceeded.value)
    quotas.charge("k", "queries", 5, None)  # no quota: nothing counted
    quotas.charge("k", "upload_bytes", 40, 50)
    quotas.refund("k", "upload_bytes", 40, 50)
    day, used, resets = quotas.usage("k")
    assert (day, used) == ("2026-12-04", {"queries": 2, "upload_bytes": 0})
    assert resets == datetime(2026, 12, 5, tzinfo=UTC)
    clock.now += timedelta(minutes=1)
    quotas.charge("k", "queries", 1, 2)
    assert quotas.usage("k")[1]["queries"] == 1


def test_seconds_until_midnight() -> None:
    assert seconds_until_midnight(datetime(2026, 12, 4, 0, 0, tzinfo=UTC)) == 86400
    assert seconds_until_midnight(datetime(2026, 12, 4, 23, 59, 59, 500000, tzinfo=UTC)) == 1
