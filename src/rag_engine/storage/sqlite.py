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
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from rag_engine.core.errors import (
    CollectionNotFoundError,
    ConflictError,
    DocumentNotFoundError,
    EvaluationBusyError,
)
from rag_engine.core.models import (
    ChunkMetadata,
    CollectionInfo,
    DistanceMetric,
    Document,
    DocumentChunk,
    Metadata,
    MetadataFilter,
    normalize_access_groups,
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
    # v3: live evaluation. Sets belong to a collection; runs and results go with their set.
    """
    CREATE TABLE eval_sets (
        id TEXT PRIMARY KEY,
        collection TEXT NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
        name TEXT NOT NULL,
        description TEXT,
        items TEXT NOT NULL,
        item_count INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (collection, name)
    );
    CREATE TABLE eval_runs (
        id TEXT PRIMARY KEY,
        set_id TEXT NOT NULL REFERENCES eval_sets(id) ON DELETE CASCADE,
        collection TEXT NOT NULL,
        status TEXT NOT NULL,
        params TEXT NOT NULL,
        snapshot TEXT,
        total INTEGER NOT NULL,
        processed INTEGER NOT NULL,
        errors INTEGER NOT NULL,
        aggregates TEXT,
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX eval_runs_set ON eval_runs (set_id, created_at);
    CREATE INDEX eval_runs_status ON eval_runs (status);
    CREATE TABLE eval_results (
        run_id TEXT NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        result TEXT NOT NULL,
        PRIMARY KEY (run_id, position)
    ) WITHOUT ROWID;
    """,
    # v4: per-document access groups (a sorted JSON array; empty: visible to every key).
    """
    ALTER TABLE documents ADD COLUMN access_groups TEXT NOT NULL DEFAULT '[]';
    """,
    # v5: daily API usage per key, for quotas.
    """
    CREATE TABLE api_usage (
        key_name TEXT NOT NULL,
        day TEXT NOT NULL,
        kind TEXT NOT NULL,
        amount INTEGER NOT NULL,
        PRIMARY KEY (key_name, day, kind)
    );
    CREATE INDEX api_usage_day ON api_usage (day);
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


_NO_POSITIONS: npt.NDArray[np.int32] = np.empty(0, dtype=np.int32)
_NO_TFS: npt.NDArray[np.float64] = np.empty(0, dtype=np.float64)


@dataclass(frozen=True, slots=True)
class LexicalSnapshot:
    """A consistent read of one collection's lexical index, in columnar form.

    ``chunk_ids`` and ``lengths`` are aligned and sorted by chunk ID; a chunk's *position* is its
    index there. ``terms`` is sorted, and the postings of ``terms[j]`` are
    ``positions[offsets[j]:offsets[j + 1]]`` (ascending, i.e. by chunk ID) with term frequencies
    ``tfs[...]``.
    """

    revision: int
    chunk_ids: list[str]
    lengths: list[int]
    terms: list[str]
    offsets: npt.NDArray[np.int64]
    positions: npt.NDArray[np.int32]
    tfs: npt.NDArray[np.float64]

    @property
    def postings_count(self) -> int:
        return len(self.positions)

    @classmethod
    def from_postings(
        cls,
        revision: int,
        chunk_ids: Sequence[str],
        lengths: Sequence[int],
        postings: Iterable[tuple[str, str, int]],
    ) -> LexicalSnapshot:
        """Build a snapshot from ``(term, chunk_id, tf)`` rows (any order); for tests and tools."""
        order = sorted(range(len(chunk_ids)), key=lambda i: chunk_ids[i])
        ids = [chunk_ids[i] for i in order]
        lookup = {cid: i for i, cid in enumerate(ids)}
        rows = sorted((term, lookup[cid], tf) for term, cid, tf in postings)
        terms = sorted({term for term, _, _ in rows})
        counts = Counter(term for term, _, _ in rows)
        offsets = np.zeros(len(terms) + 1, dtype=np.int64)
        offsets[1:] = np.cumsum([counts[t] for t in terms])
        return cls(
            revision=revision,
            chunk_ids=ids,
            lengths=[int(lengths[i]) for i in order],
            terms=terms,
            offsets=offsets,
            positions=np.array([pos for _, pos, _ in rows], dtype=np.int32),
            tfs=np.array([tf for _, _, tf in rows], dtype=np.float64),
        )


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

    def get_collection(self, name: str, *, with_counts: bool = True) -> CollectionInfo:
        """Return a collection's configuration and, by default, its document and chunk counts.

        Counting reads every row of the collection. Callers that need only the configuration
        pass ``with_counts=False`` and get zero counts.
        """
        if with_counts:
            sql = """
                SELECT c.*,
                       (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name)
                           AS document_count,
                       (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
                FROM collections c WHERE c.name = ?
                """
        else:
            sql = """
                SELECT c.*, 0 AS document_count, 0 AS chunk_count
                FROM collections c WHERE c.name = ?
                """
        rows = self._query(sql, (name,))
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
            conn.execute("DELETE FROM eval_sets WHERE collection = ?", (name,))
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

    def list_documents(
        self,
        collection: str,
        limit: int = 100,
        offset: int = 0,
        query: str | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[Document]:
        """List documents by source key; ``query`` keeps those whose title or source key
        contains it, ignoring ASCII case; ``access_groups`` keeps those the caller may see."""
        access, access_params = _access_sql(access_groups, "documents")
        if query:
            pattern = "%" + _escape_like(query) + "%"
            rows = self._query(
                "SELECT * FROM documents WHERE collection = ? "  # noqa: S608 - placeholders only
                f"AND (title LIKE ? ESCAPE '\\' OR source_key LIKE ? ESCAPE '\\'){access} "
                "ORDER BY source_key LIMIT ? OFFSET ?",
                (collection, pattern, pattern, *access_params, limit, offset),
            )
        else:
            rows = self._query(
                f"SELECT * FROM documents WHERE collection = ?{access} "  # noqa: S608
                "ORDER BY source_key LIMIT ? OFFSET ?",
                (collection, *access_params, limit, offset),
            )
        return [self._document(row) for row in rows]

    def set_access_groups(
        self, collection: str, updates: Mapping[str, Sequence[str]], updated_at: datetime
    ) -> list[str]:
        """Replace the access groups of documents; return the IDs found in ``collection``."""
        found: list[str] = []
        with self._transaction() as conn:
            for document_id, groups in updates.items():
                changed = conn.execute(
                    "UPDATE documents SET access_groups = ?, updated_at = ? "
                    "WHERE collection = ? AND id = ?",
                    (
                        json.dumps(list(normalize_access_groups(groups))),
                        updated_at.isoformat(),
                        collection,
                        document_id,
                    ),
                ).rowcount
                if changed:
                    found.append(document_id)
        return found

    def documents_by_ids(self, collection: str, document_ids: Sequence[str]) -> dict[str, Document]:
        """Fetch documents by ID; IDs not in this collection are omitted."""
        found: dict[str, Document] = {}
        unique = list(dict.fromkeys(document_ids))
        for i in range(0, len(unique), _SQLITE_MAX_PARAMS):
            batch = unique[i : i + _SQLITE_MAX_PARAMS]
            placeholders = ",".join("?" * len(batch))
            rows = self._query(
                f"SELECT * FROM documents "  # noqa: S608 - placeholders only
                f"WHERE collection = ? AND id IN ({placeholders})",
                (collection, *batch),
            )
            for row in rows:
                found[row["id"]] = self._document(row)
        return found

    def chunk_ids_by_document(
        self, collection: str, document_ids: Sequence[str]
    ) -> dict[str, list[str]]:
        """Chunk IDs in reading order for each given document that exists in this collection."""
        with self._lock:
            return {
                document_id: _document_chunk_ids(self._conn, collection, document_id)
                for document_id in dict.fromkeys(document_ids)
            }

    def update_documents_metadata(
        self, collection: str, updates: Mapping[str, Metadata], updated_at: datetime
    ) -> list[str]:
        """Replace the metadata of documents and their chunks in one transaction.

        Postings and chunk lengths do not change, so the collection revision is not bumped.
        Returns the IDs that were found; documents not in this collection are skipped.
        """
        for metadata in updates.values():
            validate_metadata_keys(metadata)
        found: list[str] = []
        with self._transaction() as conn:
            for document_id, metadata in updates.items():
                encoded = json.dumps(metadata)
                changed = conn.execute(
                    "UPDATE documents SET metadata = ?, updated_at = ? "
                    "WHERE collection = ? AND id = ?",
                    (encoded, updated_at.isoformat(), collection, document_id),
                ).rowcount
                if not changed:
                    continue
                found.append(document_id)
                conn.execute(
                    "UPDATE chunks INDEXED BY chunks_document "
                    "SET user_metadata = ?, metadata = json_set(metadata, '$.user', json(?)) "
                    "WHERE document_id = ? AND collection = ?",
                    (encoded, encoded, document_id, collection),
                )
        return found

    def delete_documents(
        self, collection: str, document_ids: Sequence[str]
    ) -> dict[str, list[str]]:
        """Delete documents in one transaction; return each deleted document's chunk IDs.

        IDs not in this collection are skipped. The revision is bumped once if any was deleted.
        """
        deleted: dict[str, list[str]] = {}
        with self._transaction() as conn:
            for document_id in dict.fromkeys(document_ids):
                chunk_ids = _document_chunk_ids(conn, collection, document_id)
                if conn.execute(
                    "DELETE FROM documents WHERE collection = ? AND id = ?",
                    (collection, document_id),
                ).rowcount:
                    deleted[document_id] = chunk_ids
            if deleted:
                _bump_revision(conn, collection)
        return deleted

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
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    json.dumps(list(document.access_groups)),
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
            access_groups=json.loads(row["access_groups"]),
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
        """Read revision, chunk lengths and all postings of a collection in one read transaction.

        SQLite returns one row per term with its chunk IDs and term frequencies concatenated, so
        the per-posting work (splitting, mapping IDs to positions) runs in C and the result goes
        straight into NumPy arrays; no per-posting Python objects outlive a term.
        """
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
                position = {r[0]: i for i, r in enumerate(chunks)}.__getitem__
                terms: list[str] = []
                counts: list[int] = []
                position_parts: list[npt.NDArray[np.int32]] = []
                tf_parts: list[npt.NDArray[np.float64]] = []
                # Chunk IDs are UUIDs, so the unit separator never occurs inside one.
                for term, count, ids, tfs in self._conn.execute(
                    "SELECT term, COUNT(*), group_concat(chunk_id, char(31)), "
                    "group_concat(tf, char(31)) FROM postings WHERE collection = ? "
                    "GROUP BY term ORDER BY term",
                    (collection,),
                ):
                    terms.append(term)
                    counts.append(count)
                    position_parts.append(
                        np.fromiter(map(position, ids.split("")), dtype=np.int32, count=count)
                    )
                    tf_parts.append(
                        np.fromiter(map(int, tfs.split("")), dtype=np.float64, count=count)
                    )
            finally:
                self._conn.execute("COMMIT")
        offsets = np.zeros(len(terms) + 1, dtype=np.int64)
        offsets[1:] = np.cumsum(counts, dtype=np.int64)
        return LexicalSnapshot(
            revision=int(row[0]) if row else 0,
            chunk_ids=[r[0] for r in chunks],
            lengths=[int(r[1]) for r in chunks],
            terms=terms,
            offsets=offsets,
            positions=np.concatenate(position_parts) if position_parts else _NO_POSITIONS,
            tfs=np.concatenate(tf_parts) if tf_parts else _NO_TFS,
        )

    def filtered_chunk_ids(
        self,
        collection: str,
        filters: MetadataFilter | None,
        access_groups: frozenset[str] | None = None,
    ) -> list[str]:
        """Return the IDs of chunks in ``collection`` that match ``filters`` and belong to
        documents a caller with ``access_groups`` may see."""
        where, params = _filter_sql(filters)
        if access_groups is not None:
            access, access_params = _access_sql(access_groups, "d")
            where += (
                " AND c.document_id IN (SELECT d.id FROM documents d "  # noqa: S608
                f"WHERE d.collection = ?{access})"
            )
            params = [*params, collection, *access_params]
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

    # -- API usage quotas ---------------------------------------------------

    def charge_usage(
        self,
        key_name: str,
        day: str,
        kind: str,
        amount: int,
        limit: int,
        prune_before: str | None = None,
    ) -> int | None:
        """Add ``amount`` to a key's usage of ``kind`` on ``day`` if the total stays within
        ``limit``; return the new total, or ``None`` (and change nothing) if it would not.

        The first charge of a key, day and kind also deletes usage rows older than
        ``prune_before``.
        """
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT amount FROM api_usage WHERE key_name = ? AND day = ? AND kind = ?",
                (key_name, day, kind),
            ).fetchall()
            current = int(rows[0][0]) if rows else 0
            total = current + amount
            if total > limit:
                return None
            if rows:
                conn.execute(
                    "UPDATE api_usage SET amount = ? WHERE key_name = ? AND day = ? AND kind = ?",
                    (total, key_name, day, kind),
                )
            else:
                conn.execute(
                    "INSERT INTO api_usage VALUES (?, ?, ?, ?)",
                    (key_name, day, kind, total),
                )
                if prune_before is not None:
                    conn.execute("DELETE FROM api_usage WHERE day < ?", (prune_before,))
        return total

    def usage_for(self, key_name: str, day: str) -> dict[str, int]:
        """A key's usage on ``day`` by kind."""
        rows = self._query(
            "SELECT kind, amount FROM api_usage WHERE key_name = ? AND day = ?",
            (key_name, day),
        )
        return {str(row["kind"]): int(row["amount"]) for row in rows}

    # -- evaluation ---------------------------------------------------------

    def create_eval_set(self, eval_set: Mapping[str, Any]) -> None:
        try:
            with self._transaction() as conn:
                if not conn.execute(
                    "SELECT 1 FROM collections WHERE name = ?", (eval_set["collection"],)
                ).fetchone():
                    raise CollectionNotFoundError(eval_set["collection"])
                conn.execute(
                    "INSERT INTO eval_sets VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        eval_set["id"],
                        eval_set["collection"],
                        eval_set["name"],
                        eval_set["description"],
                        json.dumps(eval_set["items"], ensure_ascii=False),
                        len(eval_set["items"]),
                        eval_set["created_at"],
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"An evaluation set named '{eval_set['name']}' already exists."
            ) from exc

    def get_eval_set(
        self, collection: str, set_id: str, *, with_items: bool = True
    ) -> dict[str, Any] | None:
        rows = self._query(
            f"SELECT {_eval_set_columns(with_items)} "  # noqa: S608 - fixed column names
            "FROM eval_sets WHERE id = ? AND collection = ?",
            (set_id, collection),
        )
        return self._eval_set(rows[0], with_items=with_items) if rows else None

    def list_eval_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            f"SELECT {_eval_set_columns(False)} "  # noqa: S608 - fixed column names
            "FROM eval_sets WHERE collection = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (collection, limit, offset),
        )
        return [self._eval_set(row, with_items=False) for row in rows]

    def delete_eval_set(self, collection: str, set_id: str) -> bool:
        with self._transaction() as conn:
            active = conn.execute(
                "SELECT 1 FROM eval_runs WHERE set_id = ? AND collection = ? "
                "AND status IN ('queued', 'running')",
                (set_id, collection),
            ).fetchone()
            if active:
                raise ConflictError("this set has a run in progress; cancel it first")
            deleted = conn.execute(
                "DELETE FROM eval_sets WHERE id = ? AND collection = ?", (set_id, collection)
            ).rowcount
        return deleted > 0

    @staticmethod
    def _eval_set(row: sqlite3.Row, *, with_items: bool) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": row["id"],
            "collection": row["collection"],
            "name": row["name"],
            "description": row["description"],
            "item_count": row["item_count"],
            "created_at": row["created_at"],
        }
        if with_items:
            result["items"] = json.loads(row["items"])
        return result

    def create_eval_run(self, run: Mapping[str, Any]) -> None:
        """Insert a queued run unless a run is already queued or running (one at a time)."""
        with self._transaction() as conn:
            busy = conn.execute(
                "SELECT 1 FROM eval_runs WHERE status IN ('queued', 'running')"
            ).fetchone()
            if busy:
                raise EvaluationBusyError()
            conn.execute(
                "INSERT INTO eval_runs (id, set_id, collection, status, params, total, processed, "
                "errors, created_at) VALUES (?, ?, ?, 'queued', ?, ?, 0, 0, ?)",
                (
                    run["id"],
                    run["set_id"],
                    run["collection"],
                    json.dumps(run["params"], ensure_ascii=False),
                    run["total"],
                    run["created_at"],
                ),
            )

    def claim_eval_run(self, run_id: str) -> bool:
        """Whether this process may finish ``run_id`` as interrupted: always, since one process
        owns an SQLite store."""
        return True

    def get_eval_run(self, run_id: str, collection: str | None = None) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM eval_runs WHERE id = ?", (run_id,))
        if not rows or (collection is not None and rows[0]["collection"] != collection):
            return None
        return self._eval_run(rows[0])

    def list_eval_runs(self, set_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM eval_runs WHERE set_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (set_id, limit, offset),
        )
        return [self._eval_run(row) for row in rows]

    def latest_eval_runs(self, set_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """The newest run of each set that has one, keyed by set ID, in one query."""
        if not set_ids:
            return {}
        marks = ", ".join("?" for _ in set_ids)
        sql = (
            "SELECT * FROM (SELECT eval_runs.*, ROW_NUMBER() OVER ("  # noqa: S608 - placeholders
            "PARTITION BY set_id ORDER BY created_at DESC, rowid DESC) AS newest "
            f"FROM eval_runs WHERE set_id IN ({marks})) WHERE newest = 1"
        )
        rows = self._query(sql, tuple(set_ids))
        return {row["set_id"]: self._eval_run(row) for row in rows}

    def start_eval_run(self, run_id: str, snapshot: Mapping[str, Any], started_at: str) -> bool:
        """Mark a queued run running; False if it is gone or no longer queued."""
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET status = 'running', snapshot = ?, started_at = ? "
                "WHERE id = ? AND status = 'queued'",
                (json.dumps(snapshot, ensure_ascii=False), started_at, run_id),
            ).rowcount
        return updated > 0

    def add_eval_result(
        self,
        run_id: str,
        position: int,
        item_id: str,
        result: Mapping[str, Any],
        *,
        errors: int,
    ) -> bool:
        """Store one question's result and advance the run; False unless the run is running."""
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET processed = ?, errors = ? "
                "WHERE id = ? AND status = 'running'",
                (position + 1, errors, run_id),
            ).rowcount
            if not updated:
                return False
            conn.execute(
                "INSERT INTO eval_results VALUES (?, ?, ?, ?)",
                (run_id, position, item_id, json.dumps(result, ensure_ascii=False)),
            )
        return True

    def finish_eval_run(
        self,
        run_id: str,
        status: str,
        aggregates: Mapping[str, Any],
        error: Mapping[str, Any] | None,
        finished_at: str,
    ) -> bool:
        """Finish a queued or running run; False if it is gone or already finished."""
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET status = ?, aggregates = ?, error = ?, finished_at = ? "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (
                    status,
                    json.dumps(aggregates, ensure_ascii=False),
                    json.dumps(error, ensure_ascii=False) if error is not None else None,
                    finished_at,
                    run_id,
                ),
            ).rowcount
        return updated > 0

    def list_eval_results(
        self, run_id: str, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Results in set order; ``limit=None`` returns every result from ``offset`` on."""
        rows = self._query(
            "SELECT result FROM eval_results WHERE run_id = ? ORDER BY position LIMIT ? OFFSET ?",
            (run_id, -1 if limit is None else limit, offset),
        )
        return [json.loads(row[0]) for row in rows]

    def count_eval_results(self, run_id: str) -> int:
        rows = self._query("SELECT COUNT(*) FROM eval_results WHERE run_id = ?", (run_id,))
        return int(rows[0][0])

    def unfinished_eval_runs(self) -> list[str]:
        rows = self._query(
            "SELECT id FROM eval_runs WHERE status IN ('queued', 'running') "
            "ORDER BY created_at, rowid"
        )
        return [row[0] for row in rows]

    def delete_eval_run(self, run_id: str, collection: str) -> bool:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM eval_runs WHERE id = ? AND collection = ?",
                (run_id, collection),
            ).fetchone()
            if row is None:
                return False
            if row[0] in ("queued", "running"):
                raise ConflictError("the run is still in progress; cancel it first")
            conn.execute("DELETE FROM eval_runs WHERE id = ?", (run_id,))
        return True

    @staticmethod
    def _eval_run(row: sqlite3.Row) -> dict[str, Any]:
        def load(value: str | None) -> Any:
            return json.loads(value) if value is not None else None

        return {
            "id": row["id"],
            "set_id": row["set_id"],
            "collection": row["collection"],
            "status": row["status"],
            "params": json.loads(row["params"]),
            "snapshot": load(row["snapshot"]),
            "total": row["total"],
            "processed": row["processed"],
            "errors": row["errors"],
            "aggregates": load(row["aggregates"]),
            "error": load(row["error"]),
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }


def _eval_set_columns(with_items: bool) -> str:
    columns = "id, collection, name, description, item_count, created_at"
    return f"{columns}, items" if with_items else columns


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _access_sql(access_groups: frozenset[str] | None, table: str) -> tuple[str, list[Any]]:
    """Visibility of ``table``'s rows (documents) for a caller: no groups, or a shared one."""
    if access_groups is None:
        return "", []
    public = f"{table}.access_groups = '[]'"
    if not access_groups:
        return f" AND {public}", []
    groups = sorted(access_groups)
    placeholders = ",".join("?" * len(groups))
    return (
        f" AND ({public} OR EXISTS (SELECT 1 FROM json_each({table}.access_groups) "  # noqa: S608 - placeholders only
        f"WHERE value IN ({placeholders})))",
        groups,
    )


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
