"""The metadata store type: SQLite (default, one host) or PostgreSQL (shared)."""

from __future__ import annotations

from rag_engine.storage.postgres import PostgresStore
from rag_engine.storage.sqlite import SQLiteStore

type MetadataStore = SQLiteStore | PostgresStore

__all__ = ["MetadataStore", "PostgresStore", "SQLiteStore"]
