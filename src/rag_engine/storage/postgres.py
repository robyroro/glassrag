"""PostgreSQL metadata store and lexical (inverted) index.

The same contract as :class:`~rag_engine.storage.sqlite.SQLiteStore` (the source of truth for
collections, documents, chunks, postings, ingestion jobs and evaluations), for deployments where
several processes or hosts share one metadata database. Every method returns exactly what the
SQLite store returns for the same calls; the shared test suite runs against both.

Choices that keep the two stores equivalent:

* text keys and terms use ``COLLATE "C"``, so ``ORDER BY`` matches SQLite's binary order and
  Python's sort, which the lexical snapshot relies on;
* write transactions take one transaction-scoped advisory lock, so writers are serialized as they
  are in SQLite (``BEGIN IMMEDIATE``), and a document replaced concurrently by two processes
  never fails on a key conflict;
* a lexical snapshot is read in one ``REPEATABLE READ`` transaction, so revision, lengths and
  postings are consistent;
* chunk user metadata is ``jsonb`` (metadata filters compare JSON values); other JSON payloads
  and timestamps are stored as the same text the SQLite store writes;
* insertion order (SQLite's ``rowid``) is an identity column ``seq``.

Requires the ``postgres`` extra (``psycopg``). The connection string is read from the
environment variable named by ``metadata_store.dsn_env``, never from the configuration file.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import numpy as np
import numpy.typing as npt

from rag_engine.core.errors import (
    CollectionNotFoundError,
    ConfigurationError,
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
from rag_engine.storage.sqlite import LexicalSnapshot

# Advisory lock keys (any 64-bit integers unique to this application).
_WRITE_LOCK = 0x7261_6765_6E67_0001
_MIGRATION_LOCK = 0x7261_6765_6E67_0000
_SEPARATOR = "\x1f"  # chunk IDs are UUIDs, so the unit separator never occurs inside one

_K = 'COLLATE "C"'
# Ownership of an evaluation run: a session-level advisory lock keyed by the run ID.
_RUN_LOCK = "SELECT {}(hashtextextended(%s, 0))"

# Each entry upgrades the schema by one version, mirroring the SQLite migrations. Never edit a
# released migration; append a new one.
MIGRATIONS: tuple[str, ...] = (
    f"""
    CREATE TABLE collections (
        name TEXT {_K} PRIMARY KEY,
        embedding_provider TEXT NOT NULL,
        embedding_model TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        metric TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE documents (
        id TEXT {_K} PRIMARY KEY,
        collection TEXT {_K} NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
        source_key TEXT {_K} NOT NULL,
        title TEXT {_K} NOT NULL,
        source_uri TEXT,
        mime_type TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        version INTEGER NOT NULL,
        size_bytes BIGINT NOT NULL,
        chunk_count INTEGER NOT NULL,
        metadata TEXT NOT NULL,
        created_at TEXT {_K} NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (collection, source_key)
    );
    CREATE INDEX documents_fingerprint ON documents (collection, fingerprint);
    CREATE TABLE chunks (
        id TEXT {_K} PRIMARY KEY,
        collection TEXT {_K} NOT NULL,
        document_id TEXT {_K} NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,
        text TEXT NOT NULL,
        lexical_length INTEGER NOT NULL,
        metadata TEXT NOT NULL,
        user_metadata JSONB NOT NULL
    );
    CREATE INDEX chunks_document ON chunks (document_id, ordinal);
    CREATE INDEX chunks_collection ON chunks (collection, id);
    CREATE TABLE postings (
        collection TEXT {_K} NOT NULL,
        term TEXT {_K} NOT NULL,
        chunk_id TEXT {_K} NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
        tf INTEGER NOT NULL,
        PRIMARY KEY (collection, term, chunk_id)
    );
    CREATE INDEX postings_chunk ON postings (chunk_id);
    CREATE TABLE jobs (
        id TEXT {_K} PRIMARY KEY,
        collection TEXT {_K} NOT NULL,
        status TEXT NOT NULL,
        total INTEGER NOT NULL,
        processed INTEGER NOT NULL,
        items TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    f"""
    CREATE TABLE collection_revisions (
        collection TEXT {_K} PRIMARY KEY,
        revision BIGINT NOT NULL
    );
    """,
    f"""
    CREATE TABLE eval_sets (
        id TEXT {_K} PRIMARY KEY,
        collection TEXT {_K} NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
        name TEXT {_K} NOT NULL,
        description TEXT,
        items TEXT NOT NULL,
        item_count INTEGER NOT NULL,
        created_at TEXT {_K} NOT NULL,
        seq BIGINT GENERATED ALWAYS AS IDENTITY,
        UNIQUE (collection, name)
    );
    CREATE TABLE eval_runs (
        id TEXT {_K} PRIMARY KEY,
        set_id TEXT {_K} NOT NULL REFERENCES eval_sets(id) ON DELETE CASCADE,
        collection TEXT {_K} NOT NULL,
        status TEXT NOT NULL,
        params TEXT NOT NULL,
        snapshot TEXT,
        total INTEGER NOT NULL,
        processed INTEGER NOT NULL,
        errors INTEGER NOT NULL,
        aggregates TEXT,
        error TEXT,
        created_at TEXT {_K} NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        seq BIGINT GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX eval_runs_set ON eval_runs (set_id, created_at);
    CREATE INDEX eval_runs_status ON eval_runs (status);
    CREATE TABLE eval_results (
        run_id TEXT {_K} NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        result TEXT NOT NULL,
        PRIMARY KEY (run_id, position)
    );
    """,
    # v4: per-document access groups (a sorted JSON array; empty: visible to every key).
    """
    ALTER TABLE documents ADD COLUMN access_groups JSONB NOT NULL DEFAULT '[]'::jsonb;
    """,
    # v5: daily API usage per key, for quotas.
    f"""
    CREATE TABLE api_usage (
        key_name TEXT {_K} NOT NULL,
        day TEXT {_K} NOT NULL,
        kind TEXT {_K} NOT NULL,
        amount BIGINT NOT NULL,
        PRIMARY KEY (key_name, day, kind)
    );
    CREATE INDEX api_usage_day ON api_usage (day);
    """,
)


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _psycopg() -> Any:
    try:
        import psycopg
    except ImportError as exc:
        raise ConfigurationError(
            "the PostgreSQL metadata store needs psycopg: install rag-engine[postgres]"
        ) from exc
    return psycopg


_NO_POSITIONS: npt.NDArray[np.int32] = np.empty(0, dtype=np.int32)
_NO_TFS: npt.NDArray[np.float64] = np.empty(0, dtype=np.float64)


class PostgresStore:
    """Metadata store on PostgreSQL 14 or later; one connection, serialized like the SQLite store.

    ``schema`` selects the PostgreSQL schema the tables live in (created if missing).
    """

    def __init__(self, dsn: str, *, schema: str = "public", connect_timeout: float = 10) -> None:
        psycopg = _psycopg()
        from psycopg import sql
        from psycopg.rows import dict_row

        self._errors = psycopg.errors
        self._schema = schema
        try:
            self._conn = psycopg.connect(
                dsn, autocommit=True, row_factory=dict_row, connect_timeout=int(connect_timeout)
            )
        except psycopg.OperationalError as exc:
            raise ConfigurationError(f"cannot connect to PostgreSQL: {exc}") from exc
        self._lock = threading.RLock()
        self._owned_runs: set[str] = set()
        self._conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        self._conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        self._migrate()

    # -- infrastructure -----------------------------------------------------

    def _migrate(self) -> None:
        with self._lock:
            self._conn.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK,))
            try:
                self._conn.execute(
                    "CREATE TABLE IF NOT EXISTS rag_engine_schema (version INTEGER NOT NULL)"
                )
                current = self._version()
                for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
                    with self._conn.transaction():
                        self._conn.execute(script)
                        self._conn.execute("DELETE FROM rag_engine_schema")
                        self._conn.execute("INSERT INTO rag_engine_schema VALUES (%s)", (version,))
            finally:
                self._conn.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK,))

    def _version(self) -> int:
        row = self._conn.execute("SELECT version FROM rag_engine_schema").fetchone()
        return int(row["version"]) if row else 0

    @property
    def schema_name(self) -> str:
        return self._schema

    @property
    def schema_version(self) -> int:
        with self._lock:
            return self._version()

    @contextmanager
    def _transaction(self) -> Iterator[Any]:
        with self._lock, self._conn.transaction():
            self._conn.execute("SELECT pg_advisory_xact_lock(%s)", (_WRITE_LOCK,))
            yield self._conn

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            rows: list[dict[str, Any]] = self._conn.execute(sql, params).fetchall()
            return rows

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
                    "INSERT INTO collections VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        info.name,
                        info.embedding_provider,
                        info.embedding_model,
                        info.dimension,
                        info.metric.value,
                        info.created_at.isoformat(),
                    ),
                )
        except self._errors.UniqueViolation as exc:
            raise ConflictError(f"Collection '{info.name}' already exists.") from exc

    def get_collection(self, name: str, *, with_counts: bool = True) -> CollectionInfo:
        if with_counts:
            sql = """
                SELECT c.*,
                       (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name)
                           AS document_count,
                       (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
                FROM collections c WHERE c.name = %s
                """
        else:
            sql = """
                SELECT c.*, 0 AS document_count, 0 AS chunk_count
                FROM collections c WHERE c.name = %s
                """
        rows = self._query(sql, (name,))
        if not rows:
            raise CollectionNotFoundError(name)
        return self._collection(rows[0])

    def collection_exists(self, name: str) -> bool:
        return bool(self._query("SELECT 1 FROM collections WHERE name = %s", (name,)))

    def list_collections(self, limit: int = 100, offset: int = 0) -> list[CollectionInfo]:
        rows = self._query(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name) AS document_count,
                   (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
            FROM collections c ORDER BY c.name LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        return [self._collection(row) for row in rows]

    def delete_collection(self, name: str) -> None:
        with self._transaction() as conn:
            conn.execute("DELETE FROM postings WHERE collection = %s", (name,))
            conn.execute("DELETE FROM chunks WHERE collection = %s", (name,))
            conn.execute("DELETE FROM documents WHERE collection = %s", (name,))
            conn.execute("DELETE FROM jobs WHERE collection = %s", (name,))
            conn.execute("DELETE FROM eval_sets WHERE collection = %s", (name,))
            _bump_revision(conn, name)
            deleted = conn.execute("DELETE FROM collections WHERE name = %s", (name,)).rowcount
        if not deleted:
            raise CollectionNotFoundError(name)

    @staticmethod
    def _collection(row: Mapping[str, Any]) -> CollectionInfo:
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
            "SELECT * FROM documents WHERE collection = %s AND id = %s", (collection, document_id)
        )
        if not rows:
            raise DocumentNotFoundError(document_id)
        return self._document(rows[0])

    def find_document_by_source(self, collection: str, source_key: str) -> Document | None:
        rows = self._query(
            "SELECT * FROM documents WHERE collection = %s AND source_key = %s",
            (collection, source_key),
        )
        return self._document(rows[0]) if rows else None

    def find_document_by_fingerprint(
        self, collection: str, fingerprint: str, *, exclude_source_key: str
    ) -> Document | None:
        rows = self._query(
            """SELECT * FROM documents
               WHERE collection = %s AND fingerprint = %s AND source_key != %s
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
        contains it, ignoring case; ``access_groups`` keeps those the caller may see."""
        access, access_params = _access_sql(access_groups, "documents")
        if query:
            pattern = "%" + _escape_like(query) + "%"
            rows = self._query(
                "SELECT * FROM documents WHERE collection = %s "  # noqa: S608 - placeholders only
                f"AND (title ILIKE %s ESCAPE '\\' OR source_key ILIKE %s ESCAPE '\\'){access} "
                "ORDER BY source_key LIMIT %s OFFSET %s",
                (collection, pattern, pattern, *access_params, limit, offset),
            )
        else:
            rows = self._query(
                f"SELECT * FROM documents WHERE collection = %s{access} "  # noqa: S608
                "ORDER BY source_key LIMIT %s OFFSET %s",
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
                    "UPDATE documents SET access_groups = %s::jsonb, updated_at = %s "
                    "WHERE collection = %s AND id = %s",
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
        rows = self._query(
            "SELECT * FROM documents WHERE collection = %s AND id = ANY(%s)",
            (collection, list(dict.fromkeys(document_ids))),
        )
        return {row["id"]: self._document(row) for row in rows}

    def chunk_ids_by_document(
        self, collection: str, document_ids: Sequence[str]
    ) -> dict[str, list[str]]:
        with self._lock:
            return {
                document_id: _document_chunk_ids(self._conn, collection, document_id)
                for document_id in dict.fromkeys(document_ids)
            }

    def update_documents_metadata(
        self, collection: str, updates: Mapping[str, Metadata], updated_at: datetime
    ) -> list[str]:
        for metadata in updates.values():
            validate_metadata_keys(metadata)
        found: list[str] = []
        with self._transaction() as conn:
            for document_id, metadata in updates.items():
                encoded = json.dumps(metadata)
                changed = conn.execute(
                    "UPDATE documents SET metadata = %s, updated_at = %s "
                    "WHERE collection = %s AND id = %s",
                    (encoded, updated_at.isoformat(), collection, document_id),
                ).rowcount
                if not changed:
                    continue
                found.append(document_id)
                conn.execute(
                    "UPDATE chunks SET user_metadata = %s::jsonb, "
                    "metadata = jsonb_set(metadata::jsonb, '{user}', %s::jsonb)::text "
                    "WHERE document_id = %s AND collection = %s",
                    (encoded, encoded, document_id, collection),
                )
        return found

    def delete_documents(
        self, collection: str, document_ids: Sequence[str]
    ) -> dict[str, list[str]]:
        deleted: dict[str, list[str]] = {}
        with self._transaction() as conn:
            for document_id in dict.fromkeys(document_ids):
                chunk_ids = _document_chunk_ids(conn, collection, document_id)
                if conn.execute(
                    "DELETE FROM documents WHERE collection = %s AND id = %s",
                    (collection, document_id),
                ).rowcount:
                    deleted[document_id] = chunk_ids
            if deleted:
                _bump_revision(conn, collection)
        return deleted

    def count_documents(self, collection: str) -> int:
        rows = self._query(
            "SELECT COUNT(*) AS n FROM documents WHERE collection = %s", (collection,)
        )
        return int(rows[0]["n"])

    def replace_document(
        self,
        document: Document,
        chunks: Sequence[DocumentChunk],
        term_frequencies: Sequence[Mapping[str, int]],
    ) -> list[str]:
        if len(chunks) != len(term_frequencies):
            raise ValueError("chunks and term_frequencies must be aligned")
        validate_metadata_keys(document.metadata)
        with self._transaction() as conn:
            old_ids = _document_chunk_ids(conn, document.collection, document.id)
            conn.execute(
                "DELETE FROM documents WHERE collection = %s AND id = %s",
                (document.collection, document.id),
            )
            conn.execute(
                "INSERT INTO documents "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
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
            with conn.cursor() as cursor:
                with cursor.copy(
                    "COPY chunks (id, collection, document_id, ordinal, text, lexical_length, "
                    "metadata, user_metadata) FROM STDIN"
                ) as copy:
                    for chunk, tf in zip(chunks, term_frequencies, strict=True):
                        copy.write_row(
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
                        )
                with cursor.copy(
                    "COPY postings (collection, term, chunk_id, tf) FROM STDIN"
                ) as copy:
                    for chunk, tf in zip(chunks, term_frequencies, strict=True):
                        for term, count in tf.items():
                            copy.write_row((document.collection, term, chunk.id, count))
            _bump_revision(conn, document.collection)
        return [i for i in old_ids if i not in {c.id for c in chunks}]

    def delete_document(self, collection: str, document_id: str) -> list[str]:
        with self._transaction() as conn:
            chunk_ids = _document_chunk_ids(conn, collection, document_id)
            deleted = conn.execute(
                "DELETE FROM documents WHERE collection = %s AND id = %s",
                (collection, document_id),
            ).rowcount
            if deleted:
                _bump_revision(conn, collection)
        if not deleted:
            raise DocumentNotFoundError(document_id)
        return chunk_ids

    @staticmethod
    def _document(row: Mapping[str, Any]) -> Document:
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
            access_groups=row["access_groups"],
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )

    # -- chunks -------------------------------------------------------------

    def get_chunks(self, collection: str, chunk_ids: Sequence[str]) -> dict[str, DocumentChunk]:
        rows = self._query(
            "SELECT id, collection, text, metadata FROM chunks "
            "WHERE collection = %s AND id = ANY(%s)",
            (collection, list(dict.fromkeys(chunk_ids))),
        )
        return {
            row["id"]: DocumentChunk(
                id=row["id"],
                collection=row["collection"],
                text=row["text"],
                metadata=ChunkMetadata.model_validate_json(row["metadata"]),
            )
            for row in rows
        }

    def list_chunks(self, collection: str, document_id: str) -> list[DocumentChunk]:
        with self._lock:
            ids = _document_chunk_ids(self._conn, collection, document_id)
        by_id = self.get_chunks(collection, ids)
        return [by_id[i] for i in ids if i in by_id]

    def chunk_ids(self, collection: str) -> list[str]:
        rows = self._query("SELECT id FROM chunks WHERE collection = %s", (collection,))
        return [row["id"] for row in rows]

    # -- lexical index ------------------------------------------------------

    def collection_revision(self, collection: str) -> int:
        rows = self._query(
            "SELECT revision FROM collection_revisions WHERE collection = %s", (collection,)
        )
        return int(rows[0]["revision"]) if rows else 0

    def lexical_snapshot(self, collection: str) -> LexicalSnapshot:
        """Revision, chunk lengths and all postings of a collection, from one consistent read.

        PostgreSQL aggregates each term's chunk IDs and frequencies into one string, streamed
        through a server-side cursor, so no per-posting rows cross the connection.
        """
        with self._lock, self._conn.transaction():
            self._conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            row = self._conn.execute(
                "SELECT revision FROM collection_revisions WHERE collection = %s", (collection,)
            ).fetchone()
            chunks = self._conn.execute(
                "SELECT id, lexical_length FROM chunks WHERE collection = %s ORDER BY id",
                (collection,),
            ).fetchall()
            position = {r["id"]: i for i, r in enumerate(chunks)}.__getitem__
            terms: list[str] = []
            counts: list[int] = []
            position_parts: list[npt.NDArray[np.int32]] = []
            tf_parts: list[npt.NDArray[np.float64]] = []
            with self._conn.cursor(name="rag_engine_snapshot") as cursor:
                cursor.itersize = 5000
                cursor.execute(
                    "SELECT term, COUNT(*) AS n, "
                    "string_agg(chunk_id, chr(31) ORDER BY chunk_id) AS ids, "
                    "string_agg(tf::text, chr(31) ORDER BY chunk_id) AS tfs "
                    "FROM postings WHERE collection = %s GROUP BY term ORDER BY term",
                    (collection,),
                )
                for record in cursor:
                    count = int(record["n"])
                    terms.append(record["term"])
                    counts.append(count)
                    position_parts.append(
                        np.fromiter(
                            map(position, record["ids"].split(_SEPARATOR)),
                            dtype=np.int32,
                            count=count,
                        )
                    )
                    tf_parts.append(
                        np.fromiter(
                            map(int, record["tfs"].split(_SEPARATOR)),
                            dtype=np.float64,
                            count=count,
                        )
                    )
        offsets = np.zeros(len(terms) + 1, dtype=np.int64)
        offsets[1:] = np.cumsum(counts, dtype=np.int64)
        return LexicalSnapshot(
            revision=int(row["revision"]) if row else 0,
            chunk_ids=[r["id"] for r in chunks],
            lengths=[int(r["lexical_length"]) for r in chunks],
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
        where, params = _filter_sql(filters)
        if access_groups is not None:
            access, access_params = _access_sql(access_groups, "d")
            where += (
                " AND c.document_id IN (SELECT d.id FROM documents d "  # noqa: S608
                f"WHERE d.collection = %s{access})"
            )
            params = [*params, collection, *access_params]
        rows = self._query(
            f"SELECT c.id FROM chunks c WHERE c.collection = %s{where}",  # noqa: S608 - placeholders only
            (collection, *params),
        )
        return [row["id"] for row in rows]

    def lexical_stats(self, collection: str) -> tuple[int, float]:
        row = self._query(
            "SELECT COUNT(*) AS n, COALESCE(AVG(lexical_length), 0) AS avg FROM chunks "
            "WHERE collection = %s",
            (collection,),
        )[0]
        return int(row["n"]), float(row["avg"])

    def document_frequencies(self, collection: str, terms: Sequence[str]) -> dict[str, int]:
        if not terms:
            return {}
        rows = self._query(
            "SELECT term, COUNT(*) AS n FROM postings "
            "WHERE collection = %s AND term = ANY(%s) GROUP BY term",
            (collection, list(terms)),
        )
        return {row["term"]: int(row["n"]) for row in rows}

    def postings(
        self, collection: str, terms: Sequence[str], filters: MetadataFilter | None = None
    ) -> list[tuple[str, str, int, int]]:
        if not terms:
            return []
        where, params = _filter_sql(filters)
        rows = self._query(
            "SELECT p.chunk_id, p.term, p.tf, c.lexical_length "  # noqa: S608 - placeholders only
            "FROM postings p JOIN chunks c ON c.id = p.chunk_id "
            f"WHERE p.collection = %s AND p.term = ANY(%s){where}",
            (collection, list(terms), *params),
        )
        return [
            (row["chunk_id"], row["term"], int(row["tf"]), int(row["lexical_length"]))
            for row in rows
        ]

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
                """INSERT INTO jobs VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET status = excluded.status,
                   total = excluded.total, processed = excluded.processed,
                   items = excluded.items, updated_at = excluded.updated_at""",
                (job_id, collection, status, total, processed, json.dumps(items), now, now),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM jobs WHERE id = %s", (job_id,))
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
                "SELECT amount FROM api_usage WHERE key_name = %s AND day = %s AND kind = %s",
                (key_name, day, kind),
            ).fetchall()
            current = int(rows[0]["amount"]) if rows else 0
            total = current + amount
            if total > limit:
                return None
            if rows:
                conn.execute(
                    "UPDATE api_usage SET amount = %s "
                    "WHERE key_name = %s AND day = %s AND kind = %s",
                    (total, key_name, day, kind),
                )
            else:
                conn.execute(
                    "INSERT INTO api_usage VALUES (%s, %s, %s, %s)",
                    (key_name, day, kind, total),
                )
                if prune_before is not None:
                    conn.execute("DELETE FROM api_usage WHERE day < %s", (prune_before,))
        return total

    def usage_for(self, key_name: str, day: str) -> dict[str, int]:
        """A key's usage on ``day`` by kind."""
        rows = self._query(
            "SELECT kind, amount FROM api_usage WHERE key_name = %s AND day = %s",
            (key_name, day),
        )
        return {str(row["kind"]): int(row["amount"]) for row in rows}

    # -- evaluation ---------------------------------------------------------

    def create_eval_set(self, eval_set: Mapping[str, Any]) -> None:
        try:
            with self._transaction() as conn:
                if not conn.execute(
                    "SELECT 1 FROM collections WHERE name = %s", (eval_set["collection"],)
                ).fetchone():
                    raise CollectionNotFoundError(eval_set["collection"])
                conn.execute(
                    "INSERT INTO eval_sets (id, collection, name, description, items, "
                    "item_count, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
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
        except self._errors.UniqueViolation as exc:
            raise ConflictError(
                f"An evaluation set named '{eval_set['name']}' already exists."
            ) from exc

    def get_eval_set(
        self, collection: str, set_id: str, *, with_items: bool = True
    ) -> dict[str, Any] | None:
        rows = self._query(
            f"SELECT {_eval_set_columns(with_items)} "  # noqa: S608 - fixed column names
            "FROM eval_sets WHERE id = %s AND collection = %s",
            (set_id, collection),
        )
        return self._eval_set(rows[0], with_items=with_items) if rows else None

    def list_eval_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            f"SELECT {_eval_set_columns(False)} "  # noqa: S608 - fixed column names
            "FROM eval_sets WHERE collection = %s "
            "ORDER BY created_at DESC, seq DESC LIMIT %s OFFSET %s",
            (collection, limit, offset),
        )
        return [self._eval_set(row, with_items=False) for row in rows]

    def delete_eval_set(self, collection: str, set_id: str) -> bool:
        with self._transaction() as conn:
            active = conn.execute(
                "SELECT 1 FROM eval_runs WHERE set_id = %s AND collection = %s "
                "AND status IN ('queued', 'running')",
                (set_id, collection),
            ).fetchone()
            if active:
                raise ConflictError("this set has a run in progress; cancel it first")
            deleted = conn.execute(
                "DELETE FROM eval_sets WHERE id = %s AND collection = %s", (set_id, collection)
            ).rowcount
        return bool(deleted > 0)

    @staticmethod
    def _eval_set(row: Mapping[str, Any], *, with_items: bool) -> dict[str, Any]:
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
        """Insert a queued run, owned by this process until it finishes or the process exits."""
        try:
            with self._transaction() as conn:
                busy = conn.execute(
                    "SELECT 1 FROM eval_runs WHERE status IN ('queued', 'running')"
                ).fetchone()
                if busy:
                    raise EvaluationBusyError()
                # A session lock, taken before the row is visible: another process starting up
                # cannot claim the run as interrupted while this connection lives.
                conn.execute(_RUN_LOCK.format("pg_advisory_lock"), (run["id"],))
                self._owned_runs.add(run["id"])
                self._insert_run(conn, run)
        except Exception:
            self._release_run(run["id"])
            raise

    def _insert_run(self, conn: Any, run: Mapping[str, Any]) -> None:
        conn.execute(
            "INSERT INTO eval_runs (id, set_id, collection, status, params, total, processed, "
            "errors, created_at) VALUES (%s, %s, %s, 'queued', %s, %s, 0, 0, %s)",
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
        """Take ownership of an unfinished run; False while a live process owns it.

        Ownership is a session-level advisory lock, so it ends when the owning process's
        connection closes: a run left unfinished by a crashed process can be claimed.
        """
        with self._lock:
            if run_id in self._owned_runs:
                return True
            row = self._conn.execute(_RUN_LOCK.format("pg_try_advisory_lock"), (run_id,)).fetchone()
            if row is None or not next(iter(row.values())):
                return False
            self._owned_runs.add(run_id)
            return True

    def _release_run(self, run_id: str) -> None:
        with self._lock:
            if run_id in self._owned_runs:
                self._owned_runs.discard(run_id)
                self._conn.execute(_RUN_LOCK.format("pg_advisory_unlock"), (run_id,))

    def get_eval_run(self, run_id: str, collection: str | None = None) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM eval_runs WHERE id = %s", (run_id,))
        if not rows or (collection is not None and rows[0]["collection"] != collection):
            return None
        return self._eval_run(rows[0])

    def list_eval_runs(self, set_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM eval_runs WHERE set_id = %s "
            "ORDER BY created_at DESC, seq DESC LIMIT %s OFFSET %s",
            (set_id, limit, offset),
        )
        return [self._eval_run(row) for row in rows]

    def latest_eval_runs(self, set_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not set_ids:
            return {}
        rows = self._query(
            "SELECT * FROM (SELECT eval_runs.*, ROW_NUMBER() OVER ("
            "PARTITION BY set_id ORDER BY created_at DESC, seq DESC) AS newest "
            "FROM eval_runs WHERE set_id = ANY(%s)) AS ranked WHERE newest = 1",
            (list(set_ids),),
        )
        return {row["set_id"]: self._eval_run(row) for row in rows}

    def start_eval_run(self, run_id: str, snapshot: Mapping[str, Any], started_at: str) -> bool:
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET status = 'running', snapshot = %s, started_at = %s "
                "WHERE id = %s AND status = 'queued'",
                (json.dumps(snapshot, ensure_ascii=False), started_at, run_id),
            ).rowcount
        return bool(updated > 0)

    def add_eval_result(
        self,
        run_id: str,
        position: int,
        item_id: str,
        result: Mapping[str, Any],
        *,
        errors: int,
    ) -> bool:
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET processed = %s, errors = %s "
                "WHERE id = %s AND status = 'running'",
                (position + 1, errors, run_id),
            ).rowcount
            if not updated:
                return False
            conn.execute(
                "INSERT INTO eval_results VALUES (%s, %s, %s, %s)",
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
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET status = %s, aggregates = %s, error = %s, finished_at = %s "
                "WHERE id = %s AND status IN ('queued', 'running')",
                (
                    status,
                    json.dumps(aggregates, ensure_ascii=False),
                    json.dumps(error, ensure_ascii=False) if error is not None else None,
                    finished_at,
                    run_id,
                ),
            ).rowcount
        self._release_run(run_id)
        return bool(updated > 0)

    def list_eval_results(
        self, run_id: str, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT result FROM eval_results WHERE run_id = %s "
            "ORDER BY position LIMIT %s OFFSET %s",
            (run_id, limit, offset),
        )
        return [json.loads(row["result"]) for row in rows]

    def count_eval_results(self, run_id: str) -> int:
        rows = self._query("SELECT COUNT(*) AS n FROM eval_results WHERE run_id = %s", (run_id,))
        return int(rows[0]["n"])

    def unfinished_eval_runs(self) -> list[str]:
        rows = self._query(
            "SELECT id FROM eval_runs WHERE status IN ('queued', 'running') "
            "ORDER BY created_at, seq"
        )
        return [row["id"] for row in rows]

    def delete_eval_run(self, run_id: str, collection: str) -> bool:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM eval_runs WHERE id = %s AND collection = %s",
                (run_id, collection),
            ).fetchone()
            if row is None:
                return False
            if row["status"] in ("queued", "running"):
                raise ConflictError("the run is still in progress; cancel it first")
            conn.execute("DELETE FROM eval_runs WHERE id = %s", (run_id,))
        return True

    @staticmethod
    def _eval_run(row: Mapping[str, Any]) -> dict[str, Any]:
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


def _document_chunk_ids(conn: Any, collection: str, document_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM chunks WHERE document_id = %s AND collection = %s ORDER BY ordinal",
        (document_id, collection),
    ).fetchall()
    return [row["id"] for row in rows]


def _bump_revision(conn: Any, collection: str) -> None:
    conn.execute(
        "INSERT INTO collection_revisions VALUES (%s, 1) "
        "ON CONFLICT (collection) DO UPDATE SET revision = collection_revisions.revision + 1",
        (collection,),
    )


def _eval_set_columns(with_items: bool) -> str:
    columns = "id, collection, name, description, item_count, created_at"
    return f"{columns}, items" if with_items else columns


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _access_sql(access_groups: frozenset[str] | None, table: str) -> tuple[str, list[Any]]:
    """Visibility of ``table``'s rows (documents) for a caller: no groups, or a shared one."""
    if access_groups is None:
        return "", []
    public = f"{table}.access_groups = '[]'::jsonb"
    if not access_groups:
        return f" AND {public}", []
    return f" AND ({public} OR {table}.access_groups ?| %s)", [sorted(access_groups)]


def _filter_sql(filters: MetadataFilter | None) -> tuple[str, list[Any]]:
    """Metadata filters as SQL over ``chunks c``: JSON values compared as ``jsonb``."""
    if not filters:
        return "", []
    validate_metadata_keys(filters)
    clauses: list[str] = []
    params: list[Any] = []
    for key, value in filters.items():
        if key == "document_id":
            if isinstance(value, list):
                if not value:
                    return " AND FALSE", []
                clauses.append("c.document_id = ANY(%s)")
                params.append([str(v) for v in value])
            else:
                clauses.append("c.document_id = %s")
                params.append(value)
            continue
        if isinstance(value, list):
            if not value:
                return " AND FALSE", []
            clauses.append("(c.user_metadata -> %s) = ANY(%s::jsonb[])")
            params.extend([key, [json.dumps(v) for v in value]])
        else:
            clauses.append("(c.user_metadata -> %s) = %s::jsonb")
            params.extend([key, json.dumps(value)])
    return " AND " + " AND ".join(clauses), params
