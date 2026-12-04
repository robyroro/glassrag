"""API authentication, collection- and group-level authorization and rate limiting.

Keys are configured as SHA-256 hashes, so the config file never contains usable credentials.
Clients send ``Authorization: Bearer <key>`` or ``X-API-Key: <key>``.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from dataclasses import dataclass

from rag_engine.config import ApiKeySettings, ApiSettings, is_local_url
from rag_engine.core.errors import AccessDeniedError, ConfigurationError, RagEngineError


class AuthenticationError(RagEngineError):
    code = "unauthorized"


@dataclass(frozen=True)
class Principal:
    """An authenticated caller. ``groups`` is ``None`` for a key that sees every document of its
    collections, else the access groups it is restricted to."""

    name: str
    collections: frozenset[str]
    groups: frozenset[str] | None = None

    def can_access(self, collection: str) -> bool:
        return "*" in self.collections or collection in self.collections

    def require(self, collection: str, *, whole_collection: bool = False) -> None:
        """Allow access to ``collection``; with ``whole_collection``, only for a key that is not
        restricted to access groups (the route reads or changes every document)."""
        # Same message for missing and forbidden collections to avoid confirming existence.
        if not self.can_access(collection):
            raise AccessDeniedError(f"access to collection '{collection}' is not allowed")
        if whole_collection and self.groups is not None:
            raise AccessDeniedError(
                "this API key is restricted to access groups; this route needs every document "
                "of the collection"
            )


ANONYMOUS = Principal(name="anonymous", collections=frozenset({"*"}))


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class Authenticator:
    def __init__(self, settings: ApiSettings) -> None:
        self._settings = {k.name: k for k in settings.api_keys}
        self._keys = [
            (
                k.name,
                k.sha256,
                frozenset(k.collections),
                None if k.groups is None else frozenset(k.groups),
            )
            for k in settings.api_keys
        ]

    @property
    def enabled(self) -> bool:
        return bool(self._keys)

    def key_settings(self, name: str) -> ApiKeySettings | None:
        """The configuration of the key called ``name`` (its limits and quotas)."""
        return self._settings.get(name)

    def authenticate(self, authorization: str | None, api_key: str | None) -> Principal:
        if not self._keys:
            return ANONYMOUS
        token = api_key
        if token is None and authorization:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() == "bearer":
                token = value.strip()
        if not token:
            raise AuthenticationError("missing API key")
        digest = hash_key(token)
        match: Principal | None = None
        for name, expected, collections, groups in self._keys:
            # Compare against every key to keep timing independent of which key matched.
            if hmac.compare_digest(digest, expected):
                match = Principal(name=name, collections=collections, groups=groups)
        if match is None:
            raise AuthenticationError("invalid API key")
        return match


def check_bind_safety(settings: ApiSettings) -> None:
    """Refuse to serve unauthenticated on a non-loopback interface unless explicitly allowed."""
    if settings.api_keys or settings.allow_unauthenticated_remote:
        return
    if not is_local_url(f"http://{settings.host}:{settings.port}"):
        raise ConfigurationError(
            f"refusing to listen on {settings.host} without API keys. Configure api.api_keys, "
            "bind to 127.0.0.1, or set api.allow_unauthenticated_remote = true."
        )


class RateLimiter:
    """Token bucket per client identity; a rate of 0 per minute disables limiting.

    ``per_minute`` is the default rate; :meth:`wait` takes a caller's own rate (a per-key
    override). The rate is counted per process.
    """

    def __init__(self, per_minute: int) -> None:
        self._default = per_minute
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._default > 0

    def allow(self, identity: str, per_minute: int | None = None) -> bool:
        return self.wait(identity, per_minute) == 0.0

    def wait(self, identity: str, per_minute: int | None = None) -> float:
        """Take a token: 0.0 if allowed, else the seconds until the next token."""
        rate_per_minute = self._default if per_minute is None else per_minute
        if rate_per_minute <= 0:
            return 0.0
        capacity = float(rate_per_minute)
        rate = rate_per_minute / 60.0
        now = time.monotonic()
        with self._lock:
            tokens, updated = self._buckets.get(identity, (capacity, now))
            tokens = min(capacity, tokens + (now - updated) * rate)
            if tokens < 1.0:
                self._buckets[identity] = (tokens, now)
                return (1.0 - tokens) / rate
            self._buckets[identity] = (tokens - 1.0, now)
            if len(self._buckets) > 10_000:  # bound memory under many distinct clients
                self._buckets.pop(next(iter(self._buckets)))
            return 0.0
