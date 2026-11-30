"""SQLite metadata store and lexical (inverted) index.

SQLite is the source of truth for collections, documents and chunks. Vector stores hold only
vectors plus the minimum payload needed for filtering, and any vector whose chunk is missing here
is ignored at read time. That makes partial failures between the two stores safe: the worst case
is an orphaned vector, never a result that points at deleted content.

Every query that touches documents, chunks or postings is scoped by ``collection``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from rag_engine.core.errors import CollectionNotFoundError, ConflictError, DocumentNotFoundError
from rag_engine.core.models import (
    ChunkMetadata,
    CollectionInfo,
    DistanceMetric,
    Document,
    DocumentChunk,
    MetadataFilter,
    utc_now,
    validate_metadata_keys,
)

# Each entry upgrades the schema by one version. Never edit a released migration; append a new one.
MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE collections (
        name TEXT PRIMARY KEY,
        embedding_provider TEXT NOT NULL,
        embedding_model TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        metric TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE documents (
        id TEXT PRIMARY KEY,
        collection TEXT NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
        source_key TEXT NOT NULL,
        title TEXT NOT NULL,
        source_uri TEXT,
        mime_type TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        version INTEGER NOT NULL,
        size_bytes INTEGER NOT NULL,
        chunk_count INTEGER NOT NULL,
        metadata TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (collection, source_key)
    );
    CREATE INDEX documents_fingerprint ON documents (collection, fingerprint);
    CREATE TABLE chunks (
        id TEXT PRIMARY KEY,
        collection TEXT NOT NULL,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,
        text TEXT NOT NULL,
        lexical_length INTEGER NOT NULL,
        metadata TEXT NOT NULL,
        user_metadata TEXT NOT NULL
    );
    CREATE INDEX chunks_document ON chunks (document_id, ordinal);
    CREATE INDEX chunks_collection ON chunks (collection);
    CREATE TABLE postings (
        collection TEXT NOT NULL,
        term TEXT NOT NULL,
        chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
        tf INTEGER NOT NULL,
        PRIMARY KEY (collection, term, chunk_id)
    ) WITHOUT ROWID;
    CREATE INDEX postings_chunk ON postings (chunk_id);
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY,
        collection TEXT NOT NULL,
        status TEXT NOT NULL,
        total INTEGER NOT NULL,
        processed INTEGER NOT NULL,
        items TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    # v2: a per-collection revision, bumped by every write that changes chunks or postings, so
    # in-memory lexical indexes (in this or another process) know when to rebuild.
    """
    CREATE TABLE collection_revisions (
        collection TEXT PRIMARY KEY,
        revision INTEGER NOT NULL
    );
    """,
)

_SQLITE_MAX_PARAMS = 900


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _document_chunk_ids(conn: sqlite3.Connection, collection: str, document_id: str) -> list[str]:
    # Without INDEXED BY the planner may pick chunks_collection, which scans every chunk in the
    # collection and makes each document write cost grow with the collection size.
    rows = conn.execute(
        "SELECT id FROM chunks INDEXED BY chunks_document "
        "WHERE document_id = ? AND collection = ? ORDER BY ordinal",
        (document_id, collection),
    )
    return [row[0] for row in rows]


def _bump_revision(conn: sqlite3.Connection, collection: str) -> None:
    conn.execute(
        "INSERT INTO collection_revisions VALUES (?, 1) "
        "ON CONFLICT (collection) DO UPDATE SET revision = revision + 1",
        (collection,),
    )


@dataclass(frozen=True, slots=True)
class LexicalSnapshot:
    """A consistent read of one collection's lexical index.

    ``chunk_ids`` and ``lengths`` are aligned and sorted by chunk ID. ``postings`` holds
    ``(term, chunk_id, tf)`` rows sorted by term, then chunk ID.
    """

    revision: int
    chunk_ids: list[str]
    lengths: list[int]
    postings: list[tuple[str, str, int]]


class SQLiteStore:
    def __init__(self, path: Path | str) -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._migrate()

    # -- infrastructure -----------------------------------------------------

    def _migrate(self) -> None:
        with self._lock:
            current = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
                self._conn.executescript(
                    f"BEGIN; {script} PRAGMA user_version = {version}; COMMIT;"
                )

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ping(self) -> None:
        self._query("SELECT 1")

    # -- collections --------------------------------------------------------

    def create_collection(self, info: CollectionInfo) -> None:
        try:
            with self._transaction() as conn:
                conn.execute(
                    "INSERT INTO collections VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        info.name,
                        info.embedding_provider,
                        info.embedding_model,
                        info.dimension,
                        info.metric.value,
                        info.created_at.isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Collection '{info.name}' already exists.") from exc

    def get_collection(self, name: str) -> CollectionInfo:
        rows = self._query(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name) AS document_count,
                   (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
            FROM collections c WHERE c.name = ?
            """,
            (name,),
        )
        if not rows:
            raise CollectionNotFoundError(name)
        return self._collection(rows[0])

    def collection_exists(self, name: str) -> bool:
        return bool(self._query("SELECT 1 FROM collections WHERE name = ?", (name,)))

    def list_collections(self, limit: int = 100, offset: int = 0) -> list[CollectionInfo]:
        rows = self._query(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name) AS document_count,
                   (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
            FROM collections c ORDER BY c.name LIMIT ? OFFSET ?
            """,
            (limit, offset),
        )
        return [self._collection(row) for row in rows]

    def delete_collection(self, name: str) -> None:
        with self._transaction() as conn:
            # Explicit deletes keep this fast and independent of cascade ordering.
            conn.execute("DELETE FROM postings WHERE collection = ?", (name,))
            conn.execute("DELETE FROM chunks WHERE collection = ?", (name,))
            conn.execute("DELETE FROM documents WHERE collection = ?", (name,))
            conn.execute("DELETE FROM jobs WHERE collection = ?", (name,))
            _bump_revision(conn, name)
            deleted = conn.execute("DELETE FROM collections WHERE name = ?", (name,)).rowcount
        if not deleted:
            raise CollectionNotFoundError(name)

    @staticmethod
    def _collection(row: sqlite3.Row) -> CollectionInfo:
        return CollectionInfo(
            name=row["name"],
            embedding_provider=row["embedding_provider"],
            embedding_model=row["embedding_model"],
            dimension=row["dimension"],
            metric=DistanceMetric(row["metric"]),
            created_at=_dt(row["created_at"]),
            document_count=row["document_count"],
            chunk_count=row["chunk_count"],
        )

    # -- documents ----------------------------------------------------------

    def get_document(self, collection: str, document_id: str) -> Document:
        rows = self._query(
            "SELECT * FROM documents WHERE collection = ? AND id = ?", (collection, document_id)
        )
        if not rows:
            raise DocumentNotFoundError(document_id)
        return self._document(rows[0])

    def find_document_by_source(self, collection: str, source_key: str) -> Document | None:
        rows = self._query(
            "SELECT * FROM documents WHERE collection = ? AND source_key = ?",
            (collection, source_key),
        )
        return self._document(rows[0]) if rows else None

    def find_document_by_fingerprint(
        self, collection: str, fingerprint: str, *, exclude_source_key: str
    ) -> Document | None:
        rows = self._query(
            """SELECT * FROM documents WHERE collection = ? AND fingerprint = ? AND source_key != ?
               ORDER BY created_at LIMIT 1""",
            (collection, fingerprint, exclude_source_key),
        )
        return self._document(rows[0]) if rows else None

    def list_documents(self, collection: str, limit: int = 100, offset: int = 0) -> list[Document]:
        rows = self._query(
            "SELECT * FROM documents WHERE collection = ? ORDER BY source_key LIMIT ? OFFSET ?",
            (collection, limit, offset),
        )
        return [self._document(row) for row in rows]

    def count_documents(self, collection: str) -> int:
        return int(
            self._query("SELECT COUNT(*) FROM documents WHERE collection = ?", (collection,))[0][0]
        )

    def replace_document(
        self,
        document: Document,
        chunks: Sequence[DocumentChunk],
        term_frequencies: Sequence[Mapping[str, int]],
    ) -> list[str]:
        """Atomically store a document version, replacing any previous version.

        Returns the chunk IDs of the replaced version so the caller can remove their vectors.
        """
        if len(chunks) != len(term_frequencies):
            raise ValueError("chunks and term_frequencies must be aligned")
        validate_metadata_keys(document.metadata)
        with self._transaction() as conn:
            old_ids = _document_chunk_ids(conn, document.collection, document.id)
            conn.execute(
                "DELETE FROM documents WHERE collection = ? AND id = ?",
                (document.collection, document.id),
            )
            conn.execute(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document.id,
                    document.collection,
                    document.source_key,
                    document.title,
                    document.source_uri,
                    document.mime_type,
                    document.fingerprint,
                    document.version,
                    document.size_bytes,
                    document.chunk_count,
                    json.dumps(document.metadata),
                    document.created_at.isoformat(),
                    document.updated_at.isoformat(),
                ),
            )
            conn.executemany(
                "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        chunk.id,
                        chunk.collection,
                        document.id,
                        chunk.metadata.ordinal,
                        chunk.text,
                        sum(tf.values()),
                        chunk.metadata.model_dump_json(),
                        json.dumps(chunk.metadata.user),
                    )
                    for chunk, tf in zip(chunks, term_frequencies, strict=True)
                ],
            )
            conn.executemany(
                "INSERT INTO postings VALUES (?, ?, ?, ?)",
                [
                    (document.collection, term, chunk.id, count)
                    for chunk, tf in zip(chunks, term_frequencies, strict=True)
                    for term, count in tf.items()
                ],
            )
            _bump_revision(conn, document.collection)
        return [i for i in old_ids if i not in {c.id for c in chunks}]

    def delete_document(self, collection: str, document_id: str) -> list[str]:
        with self._transaction() as conn:
            chunk_ids = _document_chunk_ids(conn, collection, document_id)
            deleted = conn.execute(
                "DELETE FROM documents WHERE collection = ? AND id = ?", (collection, document_id)
            ).rowcount
            if deleted:
                _bump_revision(conn, collection)
        if not deleted:
            raise DocumentNotFoundError(document_id)
        return chunk_ids

    @staticmethod
    def _document(row: sqlite3.Row) -> Document:
        return Document(
            id=row["id"],
            collection=row["collection"],
            source_key=row["source_key"],
            title=row["title"],
            source_uri=row["source_uri"],
            mime_type=row["mime_type"],
            fingerprint=row["fingerprint"],
            version=row["version"],
            size_bytes=row["size_bytes"],
            chunk_count=row["chunk_count"],
            metadata=json.loads(row["metadata"]),
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )

    # -- chunks -------------------------------------------------------------

    def get_chunks(self, collection: str, chunk_ids: Sequence[str]) -> dict[str, DocumentChunk]:
        """Fetch chunks by ID. IDs that do not exist *in this collection* are silently omitted."""
        found: dict[str, DocumentChunk] = {}
        unique = list(dict.fromkeys(chunk_ids))
        for i in range(0, len(unique), _SQLITE_MAX_PARAMS):
            batch = unique[i : i + _SQLITE_MAX_PARAMS]
            placeholders = ",".join("?" * len(batch))
            rows = self._query(
                f"SELECT id, collection, text, metadata FROM chunks "  # noqa: S608 - placeholders only
                f"WHERE collection = ? AND id IN ({placeholders})",
                (collection, *batch),
            )
            for row in rows:
                found[row["id"]] = DocumentChunk(
                    id=row["id"],
                    collection=row["collection"],
                    text=row["text"],
                    metadata=ChunkMetadata.model_validate_json(row["metadata"]),
                )
        return found

    def list_chunks(self, collection: str, document_id: str) -> list[DocumentChunk]:
        with self._lock:
            ids = _document_chunk_ids(self._conn, collection, document_id)
        by_id = self.get_chunks(collection, ids)
        return [by_id[i] for i in ids if i in by_id]

    def chunk_ids(self, collection: str) -> list[str]:
        return [
            row[0]
            for row in self._query("SELECT id FROM chunks WHERE collection = ?", (collection,))
        ]

    # -- lexical index ------------------------------------------------------

    def collection_revision(self, collection: str) -> int:
        """Return a counter that changes whenever the collection's chunks or postings change.

        Collections written before schema v2 report 0 until their next write.
        """
        rows = self._query(
            "SELECT revision FROM collection_revisions WHERE collection = ?", (collection,)
        )
        return int(rows[0][0]) if rows else 0

    def lexical_snapshot(self, collection: str) -> LexicalSnapshot:
        """Read revision, chunk lengths and all postings of a collection in one read transaction."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                row = self._conn.execute(
                    "SELECT revision FROM collection_revisions WHERE collection = ?", (collection,)
                ).fetchone()
                chunks = self._conn.execute(
                    "SELECT id, lexical_length FROM chunks WHERE collection = ? ORDER BY id",
                    (collection,),
                ).fetchall()
                postings = self._conn.execute(
                    "SELECT term, chunk_id, tf FROM postings WHERE collection = ? "
                    "ORDER BY term, chunk_id",
                    (collection,),
                ).fetchall()
            finally:
                self._conn.execute("COMMIT")
        return LexicalSnapshot(
            revision=int(row[0]) if row else 0,
            chunk_ids=[r[0] for r in chunks],
            lengths=[int(r[1]) for r in chunks],
            postings=[(r[0], r[1], int(r[2])) for r in postings],
        )

    def filtered_chunk_ids(self, collection: str, filters: MetadataFilter) -> list[str]:
        """Return the IDs of chunks in ``collection`` that match ``filters``."""
        where, params = _filter_sql(filters)
        rows = self._query(
            f"SELECT c.id FROM chunks c WHERE c.collection = ?{where}",  # noqa: S608 - placeholders only
            (collection, *params),
        )
        return [row[0] for row in rows]

    def lexical_stats(self, collection: str) -> tuple[int, float]:
        row = self._query(
            "SELECT COUNT(*), COALESCE(AVG(lexical_length), 0) FROM chunks WHERE collection = ?",
            (collection,),
        )[0]
        return int(row[0]), float(row[1])

    def document_frequencies(self, collection: str, terms: Sequence[str]) -> dict[str, int]:
        if not terms:
            return {}
        placeholders = ",".join("?" * len(terms))
        rows = self._query(
            f"SELECT term, COUNT(*) FROM postings "  # noqa: S608 - placeholders only
            f"WHERE collection = ? AND term IN ({placeholders}) GROUP BY term",
            (collection, *terms),
        )
        return {row[0]: int(row[1]) for row in rows}

    def postings(
        self, collection: str, terms: Sequence[str], filters: MetadataFilter | None = None
    ) -> list[tuple[str, str, int, int]]:
        """Return ``(chunk_id, term, tf, chunk_length)`` rows for the given terms."""
        if not terms:
            return []
        placeholders = ",".join("?" * len(terms))
        where, params = _filter_sql(filters)
        rows = self._query(
            f"SELECT p.chunk_id, p.term, p.tf, c.lexical_length "  # noqa: S608 - placeholders only
            f"FROM postings p JOIN chunks c ON c.id = p.chunk_id "
            f"WHERE p.collection = ? AND p.term IN ({placeholders}){where}",
            (collection, *terms, *params),
        )
        return [(row[0], row[1], int(row[2]), int(row[3])) for row in rows]

    # -- ingestion jobs -----------------------------------------------------

    def save_job(
        self,
        job_id: str,
        collection: str,
        status: str,
        total: int,
        processed: int,
        items: list[dict[str, Any]],
    ) -> None:
        now = utc_now().isoformat()
        with self._transaction() as conn:
            conn.execute(
                """INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET status = excluded.status, total = excluded.total,
                   processed = excluded.processed, items = excluded.items,
                   updated_at = excluded.updated_at""",
                (job_id, collection, status, total, processed, json.dumps(items), now, now),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row["id"],
            "collection": row["collection"],
            "status": row["status"],
            "total": row["total"],
            "processed": row["processed"],
            "items": json.loads(row["items"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


def _filter_sql(filters: MetadataFilter | None) -> tuple[str, list[Any]]:
    if not filters:
        return "", []
    validate_metadata_keys(filters)
    clauses: list[str] = []
    params: list[Any] = []
    for key, value in filters.items():
        column = "c.document_id" if key == "document_id" else "json_extract(c.user_metadata, ?)"
        if key != "document_id":
            params.append(f'$."{key}"')
        if isinstance(value, list):
            if not value:
                return " AND 0", []
            clauses.append(f"{column} IN ({','.join('?' * len(value))})")
            params.extend(value)
        else:
            clauses.append(f"{column} = ?")
            params.append(value)
    return " AND " + " AND ".join(clauses), params
