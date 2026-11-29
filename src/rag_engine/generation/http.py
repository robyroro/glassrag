"""Shared HTTP plumbing for generation providers: timeouts, retries and error normalization.

Credentials are sent only in headers and never included in log records or error messages.
"""

from __future__ import annotations

import contextlib
import json
import logging
import random
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import httpx

from rag_engine.config import is_local_url
from rag_engine.core.errors import GenerationError

logger = logging.getLogger(__name__)
_MAX_ERROR_TEXT = 300
_MAX_RETRY_AFTER_S = 30.0


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:_MAX_ERROR_TEXT]
    if isinstance(body, dict):
        error = body.get("error", body)
        if isinstance(error, dict):
            return str(error.get("message") or error.get("type") or error)[:_MAX_ERROR_TEXT]
        return str(error)[:_MAX_ERROR_TEXT]
    return str(body)[:_MAX_ERROR_TEXT]


def normalize_status_error(provider: str, response: httpx.Response) -> GenerationError:
    status = response.status_code
    message = f"HTTP {status}: {_error_text(response)}"
    if status in (401, 403):
        return GenerationError(provider, "auth", message, status_code=status)
    if status == 429:
        return GenerationError(provider, "rate_limit", message, status_code=status, retryable=True)
    if status in (408, 504):
        return GenerationError(provider, "timeout", message, status_code=status, retryable=True)
    if status >= 500:
        return GenerationError(
            provider, "server", message, status_code=status, retryable=status != 501
        )
    return GenerationError(provider, "bad_request", message, status_code=status)


class HTTPProvider:
    """Base class for HTTP generation adapters."""

    provider = "http"

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        headers: Mapping[str, str] | None = None,
        timeout_s: float = 120.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._sleep = sleep
        self._client = httpx.Client(
            base_url=self._base_url,
            headers=dict(headers or {}),
            timeout=httpx.Timeout(timeout_s, connect=min(10.0, timeout_s)),
            transport=transport,
            follow_redirects=False,
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def is_remote(self) -> bool:
        return not is_local_url(self._base_url)

    def close(self) -> None:
        self._client.close()

    def _backoff(
        self, attempt: int, error: GenerationError, response: httpx.Response | None
    ) -> None:
        delay = min(8.0, 0.5 * 2**attempt) * (0.8 + 0.4 * random.random())  # noqa: S311 - jitter only
        if response is not None and "retry-after" in response.headers:
            with contextlib.suppress(ValueError):
                delay = min(_MAX_RETRY_AFTER_S, float(response.headers["retry-after"]))
        logger.info("%s request failed (%s); retrying in %.1fs", self.provider, error.kind, delay)
        self._sleep(delay)

    def _transport_error(self, exc: httpx.HTTPError) -> GenerationError:
        if isinstance(exc, httpx.TimeoutException):
            return GenerationError(self.provider, "timeout", "request timed out", retryable=True)
        if isinstance(exc, httpx.TransportError):
            return GenerationError(
                self.provider,
                "unavailable",
                f"could not reach {self._base_url} ({type(exc).__name__})",
                retryable=True,
            )
        return GenerationError(self.provider, "protocol", f"HTTP error: {type(exc).__name__}")

    def get_json(self, path: str) -> Any:
        try:
            response = self._client.get(path, timeout=10.0)
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from exc
        if response.status_code >= 400:
            raise normalize_status_error(self.provider, response)
        return response.json()

    def post_json(self, path: str, payload: Mapping[str, Any]) -> Any:
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                response = self._client.post(path, json=payload)
                if response.status_code < 400:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise GenerationError(
                            self.provider, "protocol", "response was not valid JSON"
                        ) from exc
                error = normalize_status_error(self.provider, response)
            except httpx.HTTPError as exc:
                error = self._transport_error(exc)
            if not error.retryable or attempt >= self._max_retries:
                raise error
            self._backoff(attempt, error, response)
            attempt += 1

    @contextmanager
    def stream_lines(self, path: str, payload: Mapping[str, Any]) -> Iterator[Iterator[str]]:
        """Open a streaming POST and yield an iterator over response lines.

        Retries apply only to establishing the stream. Closing the iterator (or leaving the
        ``with`` block early) closes the connection, which is how callers cancel generation.
        """
        attempt = 0
        while True:
            try:
                with self._client.stream("POST", path, json=payload) as response:
                    if response.status_code >= 400:
                        response.read()
                        error = normalize_status_error(self.provider, response)
                    else:
                        yield response.iter_lines()
                        return
            except httpx.HTTPError as exc:
                error = self._transport_error(exc)
            if not error.retryable or attempt >= self._max_retries:
                raise error
            self._backoff(attempt, error, None)
            attempt += 1


def parse_sse_data(lines: Iterator[str]) -> Iterator[tuple[str | None, Any]]:
    """Yield ``(event, data)`` pairs from a server-sent events stream with JSON data lines."""
    event: str | None = None
    for line in lines:
        if not line:
            event = None
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                yield event, json.loads(data)
            except ValueError:
                continue
