"""Vector store adapters.

* :class:`InMemoryVectorStore` – exact brute-force search with NumPy. No persistence; intended for
  tests, notebooks and benchmark runs on small corpora.
* :class:`QdrantVectorStore` – Qdrant, either embedded (local directory, no server process) or a
  Qdrant server. Embedded mode allows a single process at a time to open the directory.

Payloads carry ``document_id``, user metadata (``user``) and the document's access groups
(``access``, absent for public documents), all for filtering. Chunk text lives in the metadata
store.
"""

from __future__ import annotations

import contextlib
import functools
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from rag_engine.core.errors import DependencyMissingError, VectorStoreError
from rag_engine.core.models import DistanceMetric, MetadataFilter
from rag_engine.core.protocols import FloatArray, VectorRecord


def payload_visible(payload: dict[str, Any], access_groups: frozenset[str] | None) -> bool:
    """Whether a caller with ``access_groups`` (``None``: unrestricted) may see a point."""
    if access_groups is None:
        return True
    groups = payload.get("access") or ()
    return not groups or not access_groups.isdisjoint(groups)


def payload_matches(
    payload: dict[str, Any],
    filters: MetadataFilter | None,
    access_groups: frozenset[str] | None = None,
) -> bool:
    if not payload_visible(payload, access_groups):
        return False
    if not filters:
        return True
    user = payload.get("user", {})
    for key, expected in filters.items():
        actual = payload.get("document_id") if key == "document_id" else user.get(key)
        candidates = expected if isinstance(expected, list) else [expected]
        # bool is a subclass of int in Python; keep True distinct from 1 as Qdrant does.
        if not any(
            actual == c and isinstance(actual, bool) == isinstance(c, bool) for c in candidates
        ):
            return False
    return True


@dataclass
class _MemoryCollection:
    dimension: int
    metric: DistanceMetric
    ids: list[str] = field(default_factory=list)
    vectors: list[FloatArray] = field(default_factory=list)
    payloads: list[dict[str, Any]] = field(default_factory=list)
    positions: dict[str, int] = field(default_factory=dict)
    matrix: FloatArray | None = None


class InMemoryVectorStore:
    name = "memory"

    def __init__(self) -> None:
        self._collections: dict[str, _MemoryCollection] = {}
        self._lock = threading.RLock()

    def _get(self, collection: str) -> _MemoryCollection:
        try:
            return self._collections[collection]
        except KeyError:
            raise VectorStoreError(self.name, f"collection '{collection}' does not exist") from None

    def create_collection(self, collection: str, dimension: int, metric: DistanceMetric) -> None:
        with self._lock:
            if collection not in self._collections:
                self._collections[collection] = _MemoryCollection(dimension, metric)

    def drop_collection(self, collection: str) -> None:
        with self._lock:
            self._collections.pop(collection, None)

    def collection_exists(self, collection: str) -> bool:
        return collection in self._collections

    def upsert(self, collection: str, records: Sequence[VectorRecord]) -> None:
        with self._lock:
            store = self._get(collection)
            for record in records:
                vector = np.asarray(record.vector, dtype=np.float32)
                if vector.shape != (store.dimension,):
                    raise VectorStoreError(
                        self.name, f"vector has shape {vector.shape}, expected ({store.dimension},)"
                    )
                if record.id in store.positions:
                    pos = store.positions[record.id]
                    store.vectors[pos] = vector
                    store.payloads[pos] = record.payload
                else:
                    store.positions[record.id] = len(store.ids)
                    store.ids.append(record.id)
                    store.vectors.append(vector)
                    store.payloads.append(record.payload)
            store.matrix = None

    def delete(self, collection: str, ids: Sequence[str]) -> None:
        with self._lock:
            store = self._collections.get(collection)
            if store is None:
                return
            remove = set(ids)
            keep = [i for i, point_id in enumerate(store.ids) if point_id not in remove]
            store.ids = [store.ids[i] for i in keep]
            store.vectors = [store.vectors[i] for i in keep]
            store.payloads = [store.payloads[i] for i in keep]
            store.positions = {point_id: i for i, point_id in enumerate(store.ids)}
            store.matrix = None

    def set_payload(self, collection: str, ids: Sequence[str], payload: dict[str, Any]) -> None:
        with self._lock:
            store = self._get(collection)
            for point_id in ids:
                pos = store.positions.get(point_id)
                if pos is not None:
                    store.payloads[pos] = dict(payload)

    def search(
        self,
        collection: str,
        vector: FloatArray,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[tuple[str, float]]:
        with self._lock:
            store = self._get(collection)
            if not store.ids:
                return []
            if store.matrix is None:
                store.matrix = np.vstack(store.vectors)
            matrix, ids, payloads = store.matrix, list(store.ids), list(store.payloads)
        query = np.asarray(vector, dtype=np.float32)
        scores: npt.NDArray[np.floating[Any]]
        if store.metric is DistanceMetric.COSINE:
            norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query) or 1.0)
            scores = (matrix @ query) / np.where(norms == 0, 1.0, norms)
            order = np.argsort(-scores, kind="stable")
        elif store.metric is DistanceMetric.DOT:
            scores = matrix @ query
            order = np.argsort(-scores, kind="stable")
        else:
            scores = np.linalg.norm(matrix - query, axis=1)
            order = np.argsort(scores, kind="stable")
        results: list[tuple[str, float]] = []
        for index in order:
            if payload_matches(payloads[index], filters, access_groups):
                results.append((ids[index], float(scores[index])))
                if len(results) >= limit:
                    break
        return results

    def count(self, collection: str) -> int:
        store = self._collections.get(collection)
        return len(store.ids) if store else 0

    def close(self) -> None:
        return None


def _locked[T](method: Callable[..., T]) -> Callable[..., T]:
    @functools.wraps(method)
    def wrapper(self: QdrantVectorStore, *args: Any, **kwargs: Any) -> T:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class QdrantVectorStore:
    name = "qdrant"
    _BATCH = 256

    def __init__(
        self,
        *,
        path: Path | None = None,
        url: str | None = None,
        api_key: str | None = None,
        prefix: str = "rag_engine_",
        timeout_s: float = 10.0,
    ) -> None:
        try:
            from qdrant_client import QdrantClient, models
        except ImportError as exc:
            raise DependencyMissingError("qdrant-client", "qdrant") from exc
        self._models = models
        self._prefix = prefix
        self._embedded = not url
        # Embedded Qdrant is not documented as thread-safe; serialize calls in this process.
        self._lock = threading.RLock()
        try:
            if url:
                self._client = QdrantClient(url=url, api_key=api_key, timeout=int(timeout_s))
            else:
                if path is None:
                    raise VectorStoreError(self.name, "either 'path' or 'url' is required")
                path.mkdir(parents=True, exist_ok=True)
                self._client = QdrantClient(path=str(path))
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError(self.name, f"could not open Qdrant: {exc}") from exc

    def _name(self, collection: str) -> str:
        return f"{self._prefix}{collection}"

    def _distance(self, metric: DistanceMetric) -> Any:
        d = self._models.Distance
        return {
            DistanceMetric.COSINE: d.COSINE,
            DistanceMetric.DOT: d.DOT,
            DistanceMetric.EUCLIDEAN: d.EUCLID,
        }[metric]

    @_locked
    def create_collection(self, collection: str, dimension: int, metric: DistanceMetric) -> None:
        name = self._name(collection)
        try:
            if self._client.collection_exists(name):
                return
            self._client.create_collection(
                name,
                vectors_config=self._models.VectorParams(
                    size=dimension, distance=self._distance(metric)
                ),
            )
            # Payload indexes speed up filtered search on a server; embedded mode ignores them.
            if not self._embedded:
                for field_name in ("document_id", "access"):
                    self._client.create_payload_index(
                        name,
                        field_name=field_name,
                        field_schema=self._models.PayloadSchemaType.KEYWORD,
                    )
        except Exception as exc:
            raise VectorStoreError(self.name, f"could not create collection: {exc}") from exc

    @_locked
    def drop_collection(self, collection: str) -> None:
        try:
            if self._client.collection_exists(self._name(collection)):
                self._client.delete_collection(self._name(collection))
        except Exception as exc:
            raise VectorStoreError(self.name, f"could not delete collection: {exc}") from exc

    @_locked
    def collection_exists(self, collection: str) -> bool:
        try:
            return bool(self._client.collection_exists(self._name(collection)))
        except Exception as exc:
            raise VectorStoreError(self.name, str(exc), retryable=True) from exc

    @_locked
    def upsert(self, collection: str, records: Sequence[VectorRecord]) -> None:
        points = self._models
        try:
            for i in range(0, len(records), self._BATCH):
                batch = records[i : i + self._BATCH]
                self._client.upsert(
                    self._name(collection),
                    points=[
                        points.PointStruct(
                            id=r.id, vector=np.asarray(r.vector).tolist(), payload=r.payload
                        )
                        for r in batch
                    ],
                    wait=True,
                )
        except Exception as exc:
            raise VectorStoreError(self.name, f"upsert failed: {exc}", retryable=True) from exc

    @_locked
    def delete(self, collection: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        try:
            if not self._client.collection_exists(self._name(collection)):
                return  # as the other stores: nothing to delete
            for i in range(0, len(ids), self._BATCH):
                self._client.delete(
                    self._name(collection),
                    points_selector=self._models.PointIdsList(
                        points=list(ids[i : i + self._BATCH])
                    ),
                    wait=True,
                )
        except Exception as exc:
            raise VectorStoreError(self.name, f"delete failed: {exc}", retryable=True) from exc

    @_locked
    def set_payload(self, collection: str, ids: Sequence[str], payload: dict[str, Any]) -> None:
        if not ids:
            return
        name = self._name(collection)
        try:
            # Qdrant refuses a payload update naming a point it does not have; skip those.
            present: list[str] = []
            for i in range(0, len(ids), self._BATCH):
                points = self._client.retrieve(
                    name, ids=list(ids[i : i + self._BATCH]), with_payload=False
                )
                present.extend(str(point.id) for point in points)
            for i in range(0, len(present), self._BATCH):
                self._client.overwrite_payload(
                    name,
                    payload=payload,
                    points=self._models.PointIdsList(points=list(present[i : i + self._BATCH])),
                    wait=True,
                )
        except Exception as exc:
            raise VectorStoreError(
                self.name, f"payload update failed: {exc}", retryable=True
            ) from exc

    def _filter(
        self, filters: MetadataFilter | None, access_groups: frozenset[str] | None = None
    ) -> Any:
        if not filters and access_groups is None:
            return None
        m = self._models
        conditions: list[Any] = []
        if access_groups is not None:
            # Missing, null and empty ``access`` all count as empty: public documents.
            public = m.IsEmptyCondition(is_empty=m.PayloadField(key="access"))
            if access_groups:
                shared = m.FieldCondition(key="access", match=m.MatchAny(any=sorted(access_groups)))
                conditions.append(m.Filter(should=[public, shared]))
            else:
                conditions.append(public)
        for key, value in (filters or {}).items():
            field_name = "document_id" if key == "document_id" else f"user.{key}"
            match = (
                m.MatchAny(any=list(value))
                if isinstance(value, list)
                else m.MatchValue(value=value)
            )
            conditions.append(m.FieldCondition(key=field_name, match=match))
        return m.Filter(must=conditions)

    @_locked
    def search(
        self,
        collection: str,
        vector: FloatArray,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[tuple[str, float]]:
        try:
            response = self._client.query_points(
                self._name(collection),
                query=np.asarray(vector).tolist(),
                limit=limit,
                query_filter=self._filter(filters, access_groups),
                with_payload=False,
            )
        except Exception as exc:
            raise VectorStoreError(self.name, f"search failed: {exc}", retryable=True) from exc
        return [(str(point.id), float(point.score)) for point in response.points]

    @_locked
    def count(self, collection: str) -> int:
        try:
            if not self._client.collection_exists(self._name(collection)):
                return 0
            return int(self._client.count(self._name(collection), exact=True).count)
        except Exception as exc:
            raise VectorStoreError(self.name, f"count failed: {exc}", retryable=True) from exc

    @_locked
    def close(self) -> None:
        with contextlib.suppress(Exception):  # closing is best effort
            self._client.close()
