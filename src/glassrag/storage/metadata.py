"""The metadata store type: SQLite (default, one host) or PostgreSQL (shared)."""

from __future__ import annotations

from glassrag.storage.postgres import PostgresStore
from glassrag.storage.sqlite import SQLiteStore

type MetadataStore = SQLiteStore | PostgresStore

__all__ = ["MetadataStore", "PostgresStore", "SQLiteStore"]
