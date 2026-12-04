"""Rules shared by the sync and async clients: headers, request IDs, retries, errors."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping

import httpx

from rag_engine import __version__
from rag_engine.client.errors import ApiError

API_PREFIX = "/api/v1"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
API_KEY_ENV = "RAG_ENGINE_API_KEY"
RETRY_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRY_AFTER = 30.0


def new_request_id() -> str:
    return secrets.token_hex(16)


def default_headers(api_key: str | None, extra: Mapping[str, str] | None) -> dict[str, str]:
    """Headers sent with every request; the key falls back to RAG_ENGINE_API_KEY."""
    key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
    headers = {"User-Agent": f"rag-engine-client/{__version__}", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    headers.update(extra or {})
    return headers


def should_retry_status(status: int) -> bool:
    return status in RETRY_STATUSES


def backoff(attempt: int) -> float:
    """0.5 s, 1 s, 2 s, ... capped at 8 s."""
    return min(0.5 * 2.0**attempt, 8.0)


def retry_delay(attempt: int, response: httpx.Response | None) -> float:
    """How long to wait before retry ``attempt`` (0-based); 429 and 503 honour Retry-After."""
    if response is not None and response.status_code in (429, 503):
        header = response.headers.get("Retry-After")
        if header is not None:
            try:
                return min(max(float(header), 0.0), MAX_RETRY_AFTER)
            except ValueError:
                pass
    return backoff(attempt)


def response_request_id(response: httpx.Response, sent: str) -> str:
    return str(response.headers.get("X-Request-ID") or sent)


def error_from_response(response: httpx.Response, sent_request_id: str) -> ApiError:
    """Build an ApiError from the error envelope, or from the status line without one.

    A streamed response must be read before this is called.
    """
    request_id = response_request_id(response, sent_request_id)
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if (
        isinstance(error, dict)
        and isinstance(error.get("code"), str)
        and isinstance(error.get("message"), str)
    ):
        details = error.get("details")
        return ApiError(
            response.status_code,
            error["code"],
            error["message"],
            request_id=error.get("request_id") or request_id,
            details=details if isinstance(details, list) else None,
        )
    reason = response.reason_phrase or "Error"
    return ApiError(
        response.status_code,
        "http_error",
        f"the server answered {response.status_code} {reason}",
        request_id=request_id,
    )
