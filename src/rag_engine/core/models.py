"""Core data contracts shared by every engine component.

These models are deliberately independent of the API, storage backends and model providers so the
engine can be embedded as a library. They are immutable; components create new instances rather
than mutating shared state.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MetadataValue = str | int | float | bool | None
Metadata = dict[str, MetadataValue]
FilterValue = str | int | float | bool | list[str] | list[int]
MetadataFilter = dict[str, FilterValue]

COLLECTION_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
ACCESS_GROUP_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$")
MAX_ACCESS_GROUPS = 32
METADATA_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")


def utc_now() -> datetime:
    return datetime.now(UTC)


def validate_collection_name(name: str) -> str:
    if not COLLECTION_NAME_PATTERN.fullmatch(name):
        raise ValueError(
            "collection names must be 1-63 characters of lowercase letters, digits, '_' or '-', "
            "starting with a letter or digit"
        )
    return name


def validate_metadata_keys(metadata: dict[str, Any]) -> None:
    for key in metadata:
        if not METADATA_KEY_PATTERN.fullmatch(key):
            raise ValueError(f"invalid metadata key {key!r}")


def normalize_access_groups(groups: Iterable[str]) -> tuple[str, ...]:
    """Validate access group names and return them sorted and unique."""
    if isinstance(groups, str):
        raise ValueError("access groups must be a list of names, not a string")  # noqa: TRY004 - pydantic wants ValueError
    unique: set[str] = set()
    for group in groups:
        if not isinstance(group, str) or not ACCESS_GROUP_PATTERN.fullmatch(group):
            raise ValueError(f"invalid access group {group!r}")
        unique.add(group)
    if len(unique) > MAX_ACCESS_GROUPS:
        raise ValueError(f"at most {MAX_ACCESS_GROUPS} access groups per document")
    return tuple(sorted(unique))


def can_read(document_groups: Iterable[str], caller: frozenset[str] | None) -> bool:
    """Whether a caller with ``caller`` groups (``None``: unrestricted) sees a document."""
    if caller is None:
        return True
    groups = set(document_groups)
    return not groups or bool(groups & caller)


def can_write(document_groups: Iterable[str], caller: frozenset[str] | None) -> bool:
    """Whether a caller may change a document: unrestricted, or the document's groups are a
    non-empty subset of the caller's."""
    if caller is None:
        return True
    groups = set(document_groups)
    return bool(groups) and groups <= caller


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DistanceMetric(StrEnum):
    COSINE = "cosine"
    DOT = "dot"
    EUCLIDEAN = "euclidean"


class RetrievalMode(StrEnum):
    DENSE = "dense"
    SPARSE = "sparse"
    HYBRID = "hybrid"
    AUTO = "auto"  # chosen per query by the router; traces record the mode that ran


class SegmentKind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    CODE = "code"
    TABLE_ROW = "table_row"
    RECORD = "record"
    PAGE = "page"


# ---------------------------------------------------------------------------
# Parsing and documents
# ---------------------------------------------------------------------------


class Segment(_Frozen):
    """A contiguous span of a parsed document's normalized text with structural provenance.

    Offsets index into :attr:`ParsedDocument.text`. ``page`` is the 1-based physical page index
    reported by the parser; it is only set when the format has reliable page boundaries (PDF).
    """

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    kind: SegmentKind
    page: int | None = None
    heading_path: tuple[str, ...] = ()
    label: str | None = None


class ParsedDocument(_Frozen):
    text: str
    segments: tuple[Segment, ...]
    title: str | None = None
    page_count: int | None = None
    extracted_metadata: Metadata = Field(default_factory=dict)


class SourceLocation(_Frozen):
    """Where a chunk came from.

    ``char_start``/``char_end`` index the normalized extracted text of the document version, not the
    raw file bytes. Page numbers are omitted when the source format has no reliable pages.
    """

    char_start: int
    char_end: int
    page_start: int | None = None
    page_end: int | None = None
    heading_path: tuple[str, ...] = ()
    label: str | None = None


class Document(_Frozen):
    id: str
    collection: str
    source_key: str
    title: str
    source_uri: str | None = None
    mime_type: str
    fingerprint: str
    version: int = Field(ge=1)
    size_bytes: int = Field(ge=0)
    chunk_count: int = Field(ge=0)
    metadata: Metadata = Field(default_factory=dict)
    access_groups: tuple[str, ...] = ()
    created_at: datetime
    updated_at: datetime

    @field_validator("access_groups", mode="before")
    @classmethod
    def _check_access_groups(cls, value: Any) -> tuple[str, ...]:
        return normalize_access_groups(value or ())


class DeletedDocumentInfo(_Frozen):
    document_id: str
    chunks_removed: int


class BulkDeleteReport(_Frozen):
    """Documents deleted by one bulk request; ``missing`` lists IDs not in the collection."""

    deleted: tuple[DeletedDocumentInfo, ...]
    missing: tuple[str, ...] = ()


class MetadataUpdateReport(_Frozen):
    """Documents whose metadata one bulk request changed; ``missing`` lists IDs not found."""

    updated: tuple[Document, ...]
    missing: tuple[str, ...] = ()


class ChunkMetadata(_Frozen):
    document_id: str
    document_title: str
    document_version: int
    source_uri: str | None = None
    mime_type: str
    ordinal: int = Field(ge=0)
    strategy: str
    token_count: int = Field(ge=0)
    location: SourceLocation
    parent_id: str | None = None
    user: Metadata = Field(default_factory=dict)


class DocumentChunk(_Frozen):
    id: str
    collection: str
    text: str
    metadata: ChunkMetadata


class CollectionInfo(_Frozen):
    name: str
    embedding_provider: str
    embedding_model: str
    dimension: int
    metric: DistanceMetric
    created_at: datetime
    document_count: int = 0
    chunk_count: int = 0


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------


class IngestionStatus(StrEnum):
    INDEXED = "indexed"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class IngestionItemResult(_Frozen):
    source: str
    status: IngestionStatus
    document_id: str | None = None
    version: int | None = None
    chunk_count: int = 0
    duplicate_of: str | None = None
    error_code: str | None = None
    error: str | None = None
    elapsed_ms: float = 0.0


class IngestionReport(_Frozen):
    collection: str
    items: tuple[IngestionItemResult, ...]
    elapsed_ms: float

    def count(self, status: IngestionStatus) -> int:
        return sum(1 for item in self.items if item.status is status)

    @property
    def failed(self) -> int:
        return self.count(IngestionStatus.FAILED)


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


class Candidate(_Frozen):
    """A ranked chunk reference produced by one retrieval stage.

    ``score`` semantics depend on the stage and are named by the stage's ``score_kind``.
    """

    chunk_id: str
    score: float
    rank: int = Field(ge=1)


class StageTrace(_Frozen):
    name: str
    latency_ms: float
    score_kind: str | None = None
    candidates: tuple[Candidate, ...] = ()
    detail: dict[str, Any] = Field(default_factory=dict)


class RetrievalTrace(_Frozen):
    original_query: str
    processed_query: str
    mode: RetrievalMode
    stages: tuple[StageTrace, ...]
    total_latency_ms: float
    warnings: tuple[str, ...] = ()

    def stage(self, name: str) -> StageTrace | None:
        return next((s for s in self.stages if s.name == name), None)


MAX_QUERY_CHARS = 4000


class RetrievalRequest(_Frozen):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    collection: str
    top_k: int | None = Field(default=None, ge=1, le=200)
    mode: RetrievalMode | None = None
    filters: MetadataFilter | None = None
    rerank: bool | None = None
    candidate_k: int | None = Field(default=None, ge=1, le=1000)
    multi_step: bool | None = Field(
        default=None,
        description="Retrieve in rounds with model-written follow-up queries. None: the "
        "configured default (retrieval.multi_step.enabled).",
    )
    graph: bool | None = Field(
        default=None,
        description="Place chunks linked to the top hits by shared entities among the hits. "
        "None: the configured default (retrieval.graph.enabled).",
    )
    access_groups: frozenset[str] | None = Field(
        default=None,
        description="Groups of a restricted caller: only documents with no groups or a shared "
        "group are retrieved. None: unrestricted.",
    )

    @field_validator("collection")
    @classmethod
    def _check_collection(cls, value: str) -> str:
        return validate_collection_name(value)

    @field_validator("filters")
    @classmethod
    def _check_filters(cls, value: MetadataFilter | None) -> MetadataFilter | None:
        if value is not None:
            validate_metadata_keys(value)
        return value


class RetrievedChunk(_Frozen):
    chunk: DocumentChunk
    rank: int = Field(ge=1)
    score: float
    score_kind: str
    stage_scores: dict[str, float] = Field(default_factory=dict)


class RetrievalResult(_Frozen):
    query: str
    collection: str
    hits: tuple[RetrievedChunk, ...]
    trace: RetrievalTrace


# ---------------------------------------------------------------------------
# Context assembly and grounding
# ---------------------------------------------------------------------------


class ContextItem(_Frozen):
    marker: int = Field(ge=1)
    chunk: DocumentChunk
    text: str
    token_count: int
    truncated: bool
    retrieval_rank: int
    retrieval_score: float
    score_kind: str
    spans: tuple[tuple[int, int], ...] = Field(
        default=(),
        description="Character ranges of the chunk's text that this item's text contains.",
    )


DropReason = Literal["below_min_score", "duplicate", "document_cap", "budget"]


class DroppedCandidate(_Frozen):
    chunk_id: str
    retrieval_rank: int
    reason: DropReason


class AssembledContext(_Frozen):
    items: tuple[ContextItem, ...]
    token_count: int
    budget_tokens: int
    dropped: tuple[DroppedCandidate, ...] = ()

    def by_marker(self, marker: int) -> ContextItem | None:
        return next((item for item in self.items if item.marker == marker), None)


class Citation(_Frozen):
    """A validated reference from a generated answer to a piece of retrieved evidence.

    ``retrieval_rank`` and ``retrieval_score`` describe the retrieval ordering only; they are not a
    calibrated probability that the cited statement is correct.

    ``lexical_support`` is the lowest, over the sentences citing this source, fraction of a
    sentence's content words found in the cited text. Low values flag citations that may not
    support the statement. It is a heuristic, not an entailment judgement or a probability.

    ``entailment`` and ``contradiction`` are set when entailment checking is on
    (``grounding.entailment``): the lowest probability, over the sentences citing this source,
    that the source entails the sentence, and the highest that it contradicts one, as judged by a
    natural language inference model. ``entailed`` compares ``entailment`` with the threshold.
    """

    marker: int
    document_id: str
    document_title: str
    chunk_id: str
    source_uri: str | None
    location: SourceLocation
    excerpt: str
    retrieval_rank: int
    retrieval_score: float
    score_kind: str
    lexical_support: float | None = None
    entailment: float | None = None
    contradiction: float | None = None
    entailed: bool | None = None


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


class ChatMessage(_Frozen):
    role: Literal["system", "user", "assistant"]
    content: str


class TokenUsage(_Frozen):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class GenerationOptions(_Frozen):
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1, le=32768)
    response_format: Literal["text", "json"] = "text"
    stop: tuple[str, ...] = ()


class GenerationResult(_Frozen):
    text: str
    provider: str
    model: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    finish_reason: str | None = None
    latency_ms: float = 0.0


class GenerationChunk(_Frozen):
    """One streamed delta. The final chunk has ``done=True`` and may carry usage information."""

    text: str = ""
    done: bool = False
    usage: TokenUsage | None = None
    finish_reason: str | None = None


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    """The model answered and cited at least one piece of retrieved evidence."""
    UNSUPPORTED = "unsupported"
    """The model produced text without any valid citation; treat it as unverified."""
    ABSTAINED = "abstained"
    """No answer was produced because the evidence was missing or judged insufficient."""


class AnswerabilityCheck(_Frozen):
    """The generation model's judgement, before answering, of whether the sources answer."""

    answerable: bool
    reply: str
    latency_ms: float


class Answer(_Frozen):
    query: str
    collection: str
    status: AnswerStatus
    text: str
    citations: tuple[Citation, ...]
    invalid_citation_markers: tuple[int, ...] = ()
    abstain_reason: str | None = None
    retrieval: RetrievalResult
    context: AssembledContext
    generation: GenerationResult | None = None
    answerability: AnswerabilityCheck | None = None


@dataclass(frozen=True)
class QueryEvent:
    """A streaming event: ``retrieval``, ``context``, ``delta``, or the final ``answer``."""

    type: Literal["retrieval", "context", "delta", "answer"]
    data: Any
