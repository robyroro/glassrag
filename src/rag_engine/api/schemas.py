"""Request and response bodies specific to the HTTP API.

Core engine models (documents, retrieval results, answers) are returned as-is; these schemas cover
requests, pagination and API-only resources.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rag_engine.core.models import (
    CollectionInfo,
    Document,
    DocumentChunk,
    IngestionItemResult,
    Metadata,
    MetadataFilter,
    RetrievalMode,
)
from rag_engine.evaluation.models import (
    EvalResult,
    EvalRun,
    EvalSet,
    EvalSetSummary,
)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: list[dict[str, Any]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class Health(BaseModel):
    status: str
    version: str


class Readiness(BaseModel):
    status: str
    checks: dict[str, bool]


class UsageLimits(BaseModel):
    rate_limit_per_minute: int | None = Field(description="0 or null: unlimited.")
    max_concurrent_requests: int | None = Field(description="0 or null: unlimited.")
    queries_per_day: int | None = Field(description="null: unlimited.")
    upload_bytes_per_day: int | None = Field(description="null: unlimited.")


class Usage(BaseModel):
    key: str | None = Field(description="The API key's name; null without API keys.")
    day: str = Field(description="The UTC day the usage counts towards (YYYY-MM-DD).")
    resets_at: datetime
    limits: UsageLimits
    used: dict[str, int] = Field(description="Today's usage: queries and upload_bytes.")


class CollectionCreate(_Body):
    name: str = Field(examples=["handbook"])


class CollectionPage(BaseModel):
    items: list[CollectionInfo]
    limit: int
    offset: int
    next_offset: int | None


class DocumentPage(BaseModel):
    items: list[Document]
    limit: int
    offset: int
    next_offset: int | None


class ChunkList(BaseModel):
    items: list[DocumentChunk]


class DeletedDocument(BaseModel):
    document_id: str
    chunks_removed: int


class MetadataPatch(_Body):
    """Keys to set (``null`` is a value) and keys to remove; other keys stay as they are."""

    set: Metadata = Field(default_factory=dict, examples=[{"team": "security", "reviewed": True}])
    remove: list[str] = Field(default_factory=list, max_length=200, examples=[["draft"]])


class BulkMetadataPatch(MetadataPatch):
    document_ids: list[str] = Field(min_length=1, max_length=500)


class BulkDelete(_Body):
    document_ids: list[str] = Field(min_length=1, max_length=500)


class AccessGroupsUpdate(_Body):
    """The document's new access groups; an empty list makes it visible to every API key."""

    access_groups: list[str] = Field(max_length=32, examples=[["legal", "hr"]])


class RetrievalBody(_Body):
    query: str = Field(min_length=1, max_length=4000, examples=["How are API keys rotated?"])
    collection: str = Field(examples=["handbook"])
    top_k: int | None = Field(default=None, ge=1, le=200)
    mode: RetrievalMode | None = None
    filters: MetadataFilter | None = None
    rerank: bool | None = None
    candidate_k: int | None = Field(default=None, ge=1, le=1000)
    multi_step: bool | None = Field(
        default=None,
        description="Retrieve in rounds whose follow-up queries the generation model writes. "
        "None: the server default (retrieval.multi_step.enabled).",
    )
    graph: bool | None = Field(
        default=None,
        description="Place chunks linked to the top hits by shared entities (document titles and "
        "names) among the hits; no model. None: the server default (retrieval.graph.enabled).",
    )


class QueryBody(_Body):
    question: str = Field(min_length=1, max_length=4000, examples=["How are API keys rotated?"])
    collection: str = Field(examples=["handbook"])
    top_k: int | None = Field(default=None, ge=1, le=200)
    mode: RetrievalMode | None = None
    filters: MetadataFilter | None = None
    rerank: bool | None = None
    budget_tokens: int | None = Field(default=None, ge=64, le=200_000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    multi_step: bool | None = Field(
        default=None,
        description="Retrieve in rounds whose follow-up queries the generation model writes. "
        "None: the server default (retrieval.multi_step.enabled).",
    )
    graph: bool | None = Field(
        default=None,
        description="Place chunks linked to the top hits by shared entities (document titles and "
        "names) among the hits; no model. None: the server default (retrieval.graph.enabled).",
    )
    answerability_check: bool | None = Field(
        default=None,
        description="Ask the generation model first whether the sources state the answer, and "
        "abstain when it says no. None: the server default (grounding.answerability_check).",
    )
    stream: bool = False


class IngestionJob(BaseModel):
    id: str
    collection: str
    status: str
    total: int
    processed: int
    items: list[IngestionItemResult]
    created_at: str
    updated_at: str


class ModelInfo(BaseModel):
    embedding: dict[str, Any]
    reranker: dict[str, Any] | None
    generation: dict[str, Any] | None


EvalSetDetail = EvalSet  # the name the routes use


class EvalSetPage(BaseModel):
    items: list[EvalSetSummary]
    limit: int
    offset: int
    next_offset: int | None


class EvalRunPage(BaseModel):
    items: list[EvalRun]
    limit: int
    offset: int
    next_offset: int | None


class EvalResultPage(BaseModel):
    items: list[EvalResult]
    limit: int
    offset: int
    next_offset: int | None
    total: int
