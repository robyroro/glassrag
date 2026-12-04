"""Vector store in PostgreSQL with the pgvector extension.

For deployments that already run PostgreSQL (for example for the shared metadata store) and would
rather not run a vector database next to it. Each collection is one table in a dedicated schema;
a registry table records each collection's dimension and metric. Searches use an HNSW index
(``vector_store.index = "hnsw"``, approximate) or an exact scan (``"exact"``); filtered searches
use pgvector's iterative index scans so that a selective filter still returns ``limit`` hits.

Payloads are stored whole (``payload``), with ``document_id`` and ``access`` also in their own
columns for filtering, as the other stores filter on them. Requires the ``postgres`` extra
(``psycopg``) and pgvector 0.8.0 or later in the database. The connection string is read from the
environment variable named by ``vector_store.dsn_env``, never from the configuration file.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import threading
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np

from rag_engine.core.errors import DependencyMissingError, VectorStoreError
from rag_engine.core.models import DistanceMetric, MetadataFilter
from rag_engine.core.protocols import FloatArray, VectorRecord

MIN_VERSION = (0, 8, 0)
MAX_HNSW_DIMENSION = 2000
_MAX_IDENTIFIER = 63  # PostgreSQL truncates longer identifiers
_BATCH = 500

# operator, HNSW operator class, and how the operator's value becomes the store's score
_OPERATORS: dict[DistanceMetric, tuple[str, str]] = {
    DistanceMetric.COSINE: ("<=>", "vector_cosine_ops"),
    DistanceMetric.DOT: ("<#>", "vector_ip_ops"),
    DistanceMetric.EUCLIDEAN: ("<->", "vector_l2_ops"),
}


def _score(metric: DistanceMetric, distance: float) -> float:
    if math.isnan(distance):  # cosine distance to a zero vector
        return 0.0
    if metric is DistanceMetric.COSINE:
        return 1.0 - distance
    if metric is DistanceMetric.DOT:
        return -distance  # <#> is the negative inner product
    return distance


def vector_literal(vector: FloatArray) -> str:
    """A pgvector text literal; non-finite components are refused."""
    values = np.asarray(vector, dtype=np.float32)
    if values.ndim != 1:
        raise VectorStoreError("pgvector", f"expected a 1-D vector, got shape {values.shape}")
    if not np.all(np.isfinite(values)):
        raise VectorStoreError("pgvector", "vector contains NaN or infinite values")
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


def _index_name(table: str, kind: str) -> str:
    """A schema-unique index name within PostgreSQL's identifier limit."""
    name = f"{table}_{kind}"
    if len(name.encode()) <= _MAX_IDENTIFIER:
        return name
    digest = hashlib.sha256(table.encode()).hexdigest()[:8]
    return f"{table[: _MAX_IDENTIFIER - len(kind) - 10]}_{digest}_{kind}"


def _version(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in text.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


class PgVectorStore:
    name = "pgvector"

    def __init__(
        self,
        dsn: str,
        *,
        schema: str = "rag_engine_vectors",
        prefix: str = "rag_engine_",
        index: Literal["hnsw", "exact"] = "hnsw",
        hnsw_m: int = 16,
        hnsw_ef_construction: int = 64,
        hnsw_ef_search: int = 100,
        connect_timeout: float = 10,
    ) -> None:
        try:
            import psycopg
            from psycopg import sql
        except ImportError as exc:
            raise DependencyMissingError("psycopg", "postgres") from exc
        self._sql = sql
        self._schema = schema
        self._prefix = prefix
        self._index = index
        self._m = hnsw_m
        self._ef_construction = hnsw_ef_construction
        self._ef_search = hnsw_ef_search
        self._lock = threading.RLock()
        self._metrics: dict[str, DistanceMetric] = {}
        try:
            self._conn = psycopg.connect(
                dsn, autocommit=True, connect_timeout=max(1, int(connect_timeout))
            )
        except psycopg.Error as exc:
            raise VectorStoreError(self.name, f"cannot connect to PostgreSQL: {exc}") from exc
        try:
            self.version, extension_schema = self._ensure_extension()
            self._conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
            )
            self._conn.execute(
                sql.SQL("SET search_path TO {}, {}").format(
                    sql.Identifier(schema), sql.Identifier(extension_schema)
                )
            )
            self._conn.execute(
                sql.SQL(
                    "CREATE TABLE IF NOT EXISTS {} ("
                    'collection TEXT COLLATE "C" PRIMARY KEY, '
                    "dimension INTEGER NOT NULL, metric TEXT NOT NULL)"
                ).format(self._registry)
            )
        except VectorStoreError:
            self._conn.close()
            raise
        except psycopg.Error as exc:
            self._conn.close()
            raise VectorStoreError(self.name, f"could not prepare the schema: {exc}") from exc

    # -- setup -------------------------------------------------------------

    def _ensure_extension(self) -> tuple[str, str]:
        """Install pgvector if allowed; return its version and the schema it lives in."""
        import psycopg

        # Not permitted is fine when a superuser installed the extension already.
        with contextlib.suppress(psycopg.Error):
            self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        row = self._conn.execute(
            "SELECT e.extversion, n.nspname FROM pg_extension e "
            "JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
        ).fetchone()
        if row is None:
            raise VectorStoreError(
                self.name,
                "the pgvector extension is not installed in this database; "
                "run CREATE EXTENSION vector as a superuser",
            )
        version = str(row[0])
        if self._index == "hnsw" and _version(version) < MIN_VERSION:
            raise VectorStoreError(
                self.name,
                f"pgvector {version} is too old for filtered HNSW search; "
                'upgrade to 0.8.0 or later, or set vector_store.index = "exact"',
            )
        return version, str(row[1])

    @property
    def schema_name(self) -> str:
        return self._schema

    @property
    def _registry(self) -> Any:
        # Collection names start with a letter or digit, so no collection table can take this name.
        return self._sql.Identifier(self._prefix + "_registry")

    def _table_name(self, collection: str) -> str:
        return self._prefix + collection

    def _table(self, collection: str) -> Any:
        return self._sql.Identifier(self._table_name(collection))

    def _metric(self, collection: str) -> DistanceMetric:
        metric = self._metrics.get(collection)
        if metric is None:
            row = self._conn.execute(
                self._sql.SQL("SELECT metric FROM {} WHERE collection = %s").format(self._registry),
                (collection,),
            ).fetchone()
            if row is None:
                raise VectorStoreError(self.name, f"collection '{collection}' does not exist")
            metric = DistanceMetric(row[0])
            self._metrics[collection] = metric
        return metric

    def _fail(self, what: str, exc: Exception, *, retryable: bool = True) -> VectorStoreError:
        return VectorStoreError(self.name, f"{what}: {exc}", retryable=retryable)

    # -- collections ---------------------------------------------------------

    def create_collection(self, collection: str, dimension: int, metric: DistanceMetric) -> None:
        name = self._table_name(collection)
        if len(name.encode()) > _MAX_IDENTIFIER:
            raise VectorStoreError(
                self.name,
                f"table name '{name}' is longer than {_MAX_IDENTIFIER} bytes; "
                "use a shorter collection name or collection_prefix",
            )
        if self._index == "hnsw" and dimension > MAX_HNSW_DIMENSION:
            raise VectorStoreError(
                self.name,
                f"pgvector's HNSW index supports at most {MAX_HNSW_DIMENSION} dimensions "
                f'(got {dimension}); set vector_store.index = "exact"',
            )
        sql = self._sql
        table = self._table(collection)
        operator_class = _OPERATORS[metric][1]
        try:
            with self._lock, self._conn.transaction():
                self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (name,))
                exists = self._conn.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE collection = %s").format(self._registry),
                    (collection,),
                ).fetchone()
                if exists is not None:
                    return
                self._conn.execute(
                    sql.SQL(
                        'CREATE TABLE IF NOT EXISTS {} (id TEXT COLLATE "C" PRIMARY KEY, '
                        'document_id TEXT COLLATE "C" NOT NULL, '
                        "access TEXT[] NOT NULL DEFAULT '{{}}', payload JSONB NOT NULL, "
                        "embedding vector({}) NOT NULL)"
                    ).format(table, sql.Literal(int(dimension)))
                )
                self._conn.execute(
                    sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (document_id)").format(
                        sql.Identifier(_index_name(name, "doc")), table
                    )
                )
                if self._index == "hnsw":
                    self._conn.execute(
                        sql.SQL(
                            "CREATE INDEX IF NOT EXISTS {} ON {} USING hnsw (embedding {}) "
                            "WITH (m = {}, ef_construction = {})"
                        ).format(
                            sql.Identifier(_index_name(name, "hnsw")),
                            table,
                            sql.SQL(operator_class),
                            sql.Literal(self._m),
                            sql.Literal(self._ef_construction),
                        )
                    )
                self._conn.execute(
                    sql.SQL(
                        "INSERT INTO {} (collection, dimension, metric) VALUES (%s, %s, %s)"
                    ).format(self._registry),
                    (collection, int(dimension), metric.value),
                )
                self._metrics[collection] = metric
        except VectorStoreError:
            raise
        except Exception as exc:
            raise self._fail("could not create collection", exc, retryable=False) from exc

    def drop_collection(self, collection: str) -> None:
        name = self._table_name(collection)
        try:
            with self._lock, self._conn.transaction():
                self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (name,))
                self._conn.execute(
                    self._sql.SQL("DROP TABLE IF EXISTS {}").format(self._table(collection))
                )
                self._conn.execute(
                    self._sql.SQL("DELETE FROM {} WHERE collection = %s").format(self._registry),
                    (collection,),
                )
                self._metrics.pop(collection, None)
        except Exception as exc:
            raise self._fail("could not delete collection", exc) from exc

    def collection_exists(self, collection: str) -> bool:
        try:
            with self._lock:
                row = self._conn.execute(
                    self._sql.SQL("SELECT 1 FROM {} WHERE collection = %s").format(self._registry),
                    (collection,),
                ).fetchone()
        except Exception as exc:
            raise self._fail("could not read the registry", exc) from exc
        return row is not None

    # -- points ----------------------------------------------------------------

    def upsert(self, collection: str, records: Sequence[VectorRecord]) -> None:
        if not records:
            return
        rows = [
            (
                record.id,
                str(record.payload.get("document_id", "")),
                list(record.payload.get("access") or []),
                json.dumps(record.payload),
                vector_literal(record.vector),
            )
            for record in records
        ]
        statement = self._sql.SQL(
            "INSERT INTO {} (id, document_id, access, payload, embedding) "
            "VALUES (%s, %s, %s, %s::jsonb, %s::vector) "
            "ON CONFLICT (id) DO UPDATE SET document_id = EXCLUDED.document_id, "
            "access = EXCLUDED.access, payload = EXCLUDED.payload, embedding = EXCLUDED.embedding"
        ).format(self._table(collection))
        try:
            with self._lock:
                self._metric(collection)
                with self._conn.transaction(), self._conn.cursor() as cursor:
                    for i in range(0, len(rows), _BATCH):
                        cursor.executemany(statement, rows[i : i + _BATCH])
        except VectorStoreError:
            raise
        except Exception as exc:
            raise self._fail("upsert failed", exc) from exc

    def delete(self, collection: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        try:
            with self._lock:
                if not self.collection_exists(collection):
                    return
                for i in range(0, len(ids), _BATCH):
                    self._conn.execute(
                        self._sql.SQL("DELETE FROM {} WHERE id = ANY(%s)").format(
                            self._table(collection)
                        ),
                        (list(ids[i : i + _BATCH]),),
                    )
        except Exception as exc:
            raise self._fail("delete failed", exc) from exc

    def set_payload(self, collection: str, ids: Sequence[str], payload: dict[str, Any]) -> None:
        if not ids:
            return
        document_id = payload.get("document_id")
        statement = self._sql.SQL(
            "UPDATE {} SET payload = %s::jsonb, access = %s, "
            "document_id = COALESCE(%s, document_id) WHERE id = ANY(%s)"
        ).format(self._table(collection))
        try:
            with self._lock:
                self._metric(collection)
                with self._conn.transaction():
                    for i in range(0, len(ids), _BATCH):
                        self._conn.execute(
                            statement,
                            (
                                json.dumps(payload),
                                list(payload.get("access") or []),
                                None if document_id is None else str(document_id),
                                list(ids[i : i + _BATCH]),
                            ),
                        )
        except VectorStoreError:
            raise
        except Exception as exc:
            raise self._fail("payload update failed", exc) from exc

    def _where(
        self, filters: MetadataFilter | None, access_groups: frozenset[str] | None
    ) -> tuple[Any, list[Any]]:
        sql = self._sql
        clauses: list[Any] = []
        params: list[Any] = []
        if access_groups is not None:
            if access_groups:
                clauses.append(sql.SQL("(cardinality(access) = 0 OR access && %s::text[])"))
                params.append(sorted(access_groups))
            else:
                clauses.append(sql.SQL("cardinality(access) = 0"))
        for key, value in (filters or {}).items():
            values = value if isinstance(value, list) else [value]
            if key == "document_id":
                clauses.append(sql.SQL("document_id = ANY(%s)"))
                params.append([str(v) for v in values])
            else:
                clauses.append(sql.SQL("payload -> 'user' -> %s = ANY(%s::jsonb[])"))
                params.extend([key, [json.dumps(v) for v in values]])
        if not clauses:
            return sql.SQL(""), params
        return sql.SQL(" WHERE ") + sql.SQL(" AND ").join(clauses), params

    def search(
        self,
        collection: str,
        vector: FloatArray,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[tuple[str, float]]:
        if limit <= 0:
            return []
        sql = self._sql
        query = vector_literal(vector)
        where, params = self._where(filters, access_groups)
        try:
            with self._lock:
                metric = self._metric(collection)
                operator = sql.SQL(_OPERATORS[metric][0])
                statement = sql.SQL(
                    "SELECT id, embedding {op} %s::vector FROM {table}{where} "
                    "ORDER BY embedding {op} %s::vector LIMIT %s"
                ).format(op=operator, table=self._table(collection), where=where)
                with self._conn.transaction():
                    if self._index == "hnsw":
                        self._conn.execute(
                            "SELECT set_config('hnsw.ef_search', %s, true)", (str(self._ef_search),)
                        )
                        if filters or access_groups is not None:
                            self._conn.execute(
                                "SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"
                            )
                    rows = self._conn.execute(statement, [query, *params, query, limit]).fetchall()
        except VectorStoreError:
            raise
        except Exception as exc:
            raise self._fail("search failed", exc) from exc
        return [(str(point_id), _score(metric, float(distance))) for point_id, distance in rows]

    def count(self, collection: str) -> int:
        try:
            with self._lock:
                if not self.collection_exists(collection):
                    return 0
                row = self._conn.execute(
                    self._sql.SQL("SELECT count(*) FROM {}").format(self._table(collection))
                ).fetchone()
        except Exception as exc:
            raise self._fail("count failed", exc) from exc
        return int(row[0]) if row else 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
