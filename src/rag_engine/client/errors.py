"""Errors raised by the client. All derive from RagEngineError, like the engine's own errors."""

from __future__ import annotations

from typing import Any

from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import AssembledContext, RetrievalResult


class ClientError(RagEngineError):
    """Base class for errors the client raises."""

    code = "client_error"


class ApiError(ClientError):
    """The server answered with an error status (or an error event in a stream)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details

    def __str__(self) -> str:
        suffix = f" (request {self.request_id})" if self.request_id else ""
        return f"{self.status} {self.code}: {self.message}{suffix}"


class TransportError(ClientError):
    """The server could not be reached or did not answer in time."""

    code = "transport_error"

    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        super().__init__(message)
        self.request_id = request_id


class StreamError(ApiError):
    """A streamed answer failed after it started; carries what had arrived.

    ``status`` is 200: the HTTP response itself succeeded.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        retrieval: RetrievalResult | None = None,
        context: AssembledContext | None = None,
        text: str = "",
    ) -> None:
        super().__init__(200, code, message, request_id=request_id)
        self.retrieval = retrieval
        self.context = context
        self.text = text


class WaitTimeoutError(ClientError):
    """A job or run did not finish within the time given to ``wait``."""

    code = "wait_timeout"

    def __init__(self, message: str, last: Any) -> None:
        super().__init__(message)
        self.last = last
