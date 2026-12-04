"""Server limits: request deadlines, concurrency per caller, the ingestion queue and daily quotas.

* :class:`RequestLimits` is ASGI middleware. It answers ``504 request_timeout`` when a request has
  not started its response by ``api.request_timeout_s`` (a started stream is not cut), and
  ``429 too_many_requests`` when a caller already has its maximum of requests in progress. A
  synchronous route's worker thread cannot be interrupted: after a deadline it finishes in the
  background, and it still counts against its caller's concurrency until it does.
* :class:`IngestionQueue` runs ingestion jobs on a fixed number of worker threads and refuses jobs
  beyond a number of waiting jobs or of held bytes (``503 ingestion_queue_full``).
* :class:`Quotas` charges per-key daily usage (queries, uploaded bytes) in the metadata store, so
  processes sharing a store share the quota.

Every refusal carries ``Retry-After`` in whole seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from collections import deque
from collections.abc import Awaitable, Callable, MutableMapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from rag_engine.core.errors import PayloadTooLargeError, RagEngineError

logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

USAGE_RETENTION_DAYS = 31
QUOTA_KINDS = ("queries", "upload_bytes")


class LimitError(RagEngineError):
    """A request refused by a server limit; ``retry_after`` is in whole seconds."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RateLimitedError(LimitError):
    code = "rate_limited"


class QuotaExceededError(LimitError):
    code = "quota_exceeded"


class TooManyRequestsError(LimitError):
    code = "too_many_requests"


class QueueFullError(LimitError):
    code = "ingestion_queue_full"


def _error_body(code: str, message: str, request_id: str | None) -> bytes:
    return json.dumps(
        {"error": {"code": code, "message": message, "request_id": request_id}}
    ).encode()


async def _send_error(
    send: Send,
    scope: Scope,
    status: int,
    code: str,
    message: str,
    retry_after: int | None = None,
) -> None:
    state = scope.get("state") or {}
    body = _error_body(code, message, state.get("request_id"))
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    if retry_after is not None:
        headers.append((b"retry-after", str(retry_after).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class ConcurrencyLimiter:
    """Counts requests in progress per caller identity."""

    def __init__(self) -> None:
        self._active: dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, identity: str, limit: int) -> bool:
        with self._lock:
            current = self._active.get(identity, 0)
            if limit > 0 and current >= limit:
                return False
            self._active[identity] = current + 1
            return True

    def release(self, identity: str) -> None:
        with self._lock:
            current = self._active.get(identity, 0) - 1
            if current > 0:
                self._active[identity] = current
            else:
                self._active.pop(identity, None)

    def active(self, identity: str) -> int:
        with self._lock:
            return self._active.get(identity, 0)


Identify = Callable[[Scope], tuple[str, int] | None]
"""Returns a request's caller identity and its concurrency limit (0: none), or ``None`` when
the caller cannot be identified (the route then answers 401)."""


class RequestLimits:
    """ASGI middleware applying the deadline and the per-caller concurrency limit to API routes."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        timeout_s: float,
        prefix: str,
        exempt: tuple[str, ...],
        identify: Identify,
        limiter: ConcurrencyLimiter,
    ) -> None:
        self.app = app
        self._timeout = timeout_s
        self._prefix = prefix
        self._exempt = exempt
        self._identify = identify
        self._limiter = limiter
        self._background: set[asyncio.Future[Any]] = set()

    def _applies(self, path: str) -> bool:
        return path.startswith(self._prefix) and not path.startswith(self._exempt)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._applies(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        who = self._identify(scope)
        identity: str | None = None
        if who is not None:
            identity, limit = who
            if not self._limiter.acquire(identity, limit):
                await _send_error(
                    send,
                    scope,
                    429,
                    TooManyRequestsError.code,
                    f"at most {limit} requests of this caller may be in progress at once",
                    retry_after=1,
                )
                return
        released = False

        def release(_: object = None) -> None:
            nonlocal released
            if identity is not None and not released:
                released = True
                self._limiter.release(identity)

        if self._timeout <= 0:
            try:
                await self.app(scope, receive, send)
            finally:
                release()
            return

        started = asyncio.Event()
        timed_out = False

        async def guarded_send(message: Message) -> None:
            if timed_out:
                return  # the client already has its 504
            if message["type"] == "http.response.start":
                started.set()
            await send(message)

        task = asyncio.ensure_future(self.app(scope, receive, guarded_send))
        waiter = asyncio.ensure_future(started.wait())
        try:
            done, _ = await asyncio.wait(
                {task, waiter}, timeout=self._timeout, return_when=asyncio.FIRST_COMPLETED
            )
        except BaseException:
            task.cancel()
            waiter.cancel()
            release()
            raise
        waiter.cancel()
        if not done:
            timed_out = True
            # The route is not cancelled: a worker thread cannot be stopped, and cancelling the
            # task would stop counting work that is still running. It ends in the background,
            # its messages are dropped, and it counts against the caller until it does.
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            task.add_done_callback(release)
            task.add_done_callback(_consume)
            await _send_error(
                send,
                scope,
                504,
                "request_timeout",
                f"the request did not complete within {self._timeout:g} seconds",
            )
            return
        try:
            await task
        finally:
            release()


def _consume(task: asyncio.Future[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.debug("request finished after its deadline with %r", task.exception())


# -- ingestion queue -----------------------------------------------------------------------


@dataclass
class _Job:
    job_id: str
    size: int
    run: Callable[[], None]
    future: Future[None] = field(default_factory=Future)


class IngestionQueue:
    """A bounded queue of ingestion jobs served by a fixed number of worker threads.

    ``max_jobs`` bounds the jobs waiting for a worker; ``max_bytes`` bounds the uploaded bytes
    held by waiting and running jobs together. ``on_dropped(job_id)`` is called for every job
    that never started because the queue shut down.
    """

    def __init__(
        self,
        *,
        workers: int,
        max_jobs: int,
        max_bytes: int,
        on_dropped: Callable[[str], None],
    ) -> None:
        self._max_jobs = max_jobs
        self._max_bytes = max_bytes
        self._on_dropped = on_dropped
        self._waiting: deque[_Job] = deque()
        self._held = 0
        self._running = 0
        self._closed = False
        self._cond = threading.Condition()
        self._threads = [
            threading.Thread(target=self._work, name=f"ingestion-{i}", daemon=True)
            for i in range(workers)
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, job_id: str, size: int, run: Callable[[], None]) -> Future[None]:
        """Queue a job, or raise :class:`QueueFullError` without queueing it."""
        if size > self._max_bytes:
            raise PayloadTooLargeError(
                f"the upload ({size} bytes) exceeds the ingestion queue's limit of "
                f"{self._max_bytes} bytes; upload fewer or smaller files per request"
            )
        job = _Job(job_id, size, run)
        with self._cond:
            if self._closed:
                raise QueueFullError("the server is shutting down", retry_after=5)
            if len(self._waiting) >= self._max_jobs or self._held + size > self._max_bytes:
                raise QueueFullError(
                    "the ingestion queue is full; retry later", retry_after=self._retry_after()
                )
            self._waiting.append(job)
            self._held += size
            self._cond.notify()
        return job.future

    def _retry_after(self) -> int:
        return 5 * max(1, len(self._waiting) // max(1, len(self._threads)))

    def stats(self) -> dict[str, int]:
        with self._cond:
            return {"waiting": len(self._waiting), "running": self._running, "bytes": self._held}

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._waiting and not self._closed:
                    self._cond.wait()
                if self._closed and not self._waiting:
                    return
                job = self._waiting.popleft()
                self._running += 1
            try:
                job.run()
                job.future.set_result(None)
            except BaseException as exc:  # the job records its own failure
                job.future.set_exception(exc)
            finally:
                with self._cond:
                    self._running -= 1
                    self._held -= job.size
                    self._cond.notify_all()

    def shutdown(self, timeout_s: float = 10.0) -> None:
        """Stop taking jobs, drop the waiting ones and wait up to ``timeout_s`` for running ones."""
        with self._cond:
            self._closed = True
            dropped = list(self._waiting)
            self._waiting.clear()
            for job in dropped:
                self._held -= job.size
            self._cond.notify_all()
        for job in dropped:
            try:
                self._on_dropped(job.job_id)
            except Exception:
                logger.exception("could not record dropped ingestion job %s", job.job_id)
            job.future.set_exception(QueueFullError("the server shut down before the job ran"))
        deadline = datetime.now(UTC) + timedelta(seconds=timeout_s)
        for thread in self._threads:
            remaining = (deadline - datetime.now(UTC)).total_seconds()
            thread.join(max(0.0, remaining))


# -- quotas --------------------------------------------------------------------------------


class UsageStore(Protocol):
    """What :class:`Quotas` needs from a metadata store."""

    def charge_usage(
        self,
        key_name: str,
        day: str,
        kind: str,
        amount: int,
        limit: int,
        prune_before: str | None = None,
    ) -> int | None: ...

    def usage_for(self, key_name: str, day: str) -> dict[str, int]: ...


def seconds_until_midnight(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, math.ceil((tomorrow - now).total_seconds()))


class Quotas:
    """Per-key daily quotas, counted in the metadata store."""

    def __init__(self, store: UsageStore, clock: Callable[[], datetime] | None = None) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def charge(self, key_name: str, kind: str, amount: int, limit: int | None) -> None:
        """Charge ``amount`` of ``kind``; raise :class:`QuotaExceededError` if over ``limit``."""
        if limit is None or amount <= 0:
            return
        now = self.now()
        day = now.date()
        prune = (day - timedelta(days=USAGE_RETENTION_DAYS)).isoformat()
        total = self._store.charge_usage(key_name, day.isoformat(), kind, amount, limit, prune)
        if total is None:
            used = self._store.usage_for(key_name, day.isoformat()).get(kind, 0)
            raise QuotaExceededError(
                f"daily quota for {kind.replace('_', ' ')} exceeded "
                f"({used} of {limit} used, {amount} requested); it resets at 00:00 UTC",
                retry_after=seconds_until_midnight(now),
            )

    def refund(self, key_name: str, kind: str, amount: int, limit: int | None) -> None:
        """Give back an amount charged for a request that was then refused."""
        if limit is None or amount <= 0:
            return
        day = self.now().date().isoformat()
        self._store.charge_usage(key_name, day, kind, -amount, 2**62)

    def usage(self, key_name: str) -> tuple[str, dict[str, int], datetime]:
        """Today's date, the key's usage by kind and when the quotas reset."""
        now = self.now()
        day = now.date().isoformat()
        used = self._store.usage_for(key_name, day)
        resets = now + timedelta(seconds=seconds_until_midnight(now))
        return day, {kind: used.get(kind, 0) for kind in QUOTA_KINDS}, resets
