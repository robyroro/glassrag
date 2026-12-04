"""Provider interfaces.

The engine depends only on these protocols. Concrete adapters live in their own subpackages and
can be replaced without touching retrieval, context assembly or evaluation code.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt

from rag_engine.core.models import (
    Candidate,
    ChatMessage,
    DistanceMetric,
    GenerationChunk,
    GenerationOptions,
    GenerationResult,
    MetadataFilter,
)

FloatArray = npt.NDArray[np.float32]


@runtime_checkable
class TokenCounter(Protocol):
    """Counts tokens and reports token character spans, used for chunk sizes and context budgets."""

    name: str

    def count(self, text: str) -> int: ...

    def spans(self, text: str) -> list[tuple[int, int]]: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        """Return an array of shape ``(len(texts), dimension)``."""
        ...

    def embed_query(self, text: str) -> FloatArray:
        """Return an array of shape ``(dimension,)``."""
        ...


@dataclass(frozen=True, slots=True)
class VectorRecord:
    id: str
    vector: FloatArray
    payload: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class VectorStore(Protocol):
    """Stores chunk vectors, isolated per collection.

    Implementations must never return points from a collection other than the one requested.
    ``search`` returns ``(chunk_id, score)`` pairs best-first; see :func:`score_kind_for_metric`.
    With ``access_groups`` (a caller's groups), it returns only points whose payload has no
    ``access`` list, an empty one, or one sharing a group with the caller.
    """

    @property
    def name(self) -> str: ...

    def create_collection(
        self, collection: str, dimension: int, metric: DistanceMetric
    ) -> None: ...

    def drop_collection(self, collection: str) -> None: ...

    def collection_exists(self, collection: str) -> bool: ...

    def upsert(self, collection: str, records: Sequence[VectorRecord]) -> None: ...

    def delete(self, collection: str, ids: Sequence[str]) -> None: ...

    def set_payload(self, collection: str, ids: Sequence[str], payload: dict[str, Any]) -> None:
        """Replace the whole payload of the given points; IDs not stored are ignored."""
        ...

    def search(
        self,
        collection: str,
        vector: FloatArray,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[tuple[str, float]]: ...

    def count(self, collection: str) -> int: ...

    def close(self) -> None: ...


def score_kind_for_metric(metric: DistanceMetric) -> str:
    return {
        DistanceMetric.COSINE: "cosine_similarity",
        DistanceMetric.DOT: "dot_product",
        DistanceMetric.EUCLIDEAN: "euclidean_distance",
    }[metric]


@runtime_checkable
class Retriever(Protocol):
    """A single retrieval strategy over one collection."""

    name: str
    score_kind: str

    def retrieve(
        self,
        query: str,
        collection: str,
        limit: int,
        filters: MetadataFilter | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[Candidate]: ...


@runtime_checkable
class Reranker(Protocol):
    @property
    def model(self) -> str: ...

    score_kind: str

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        """Return one relevance score per document, aligned with the input order."""
        ...


@runtime_checkable
class GenerationProvider(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def is_remote(self) -> bool:
        """True when prompts (including retrieved document text) leave this machine."""
        ...

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult: ...

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]: ...

    def health(self) -> tuple[bool, str]:
        """Cheap availability check used by ``doctor`` and the readiness endpoint."""
        ...
