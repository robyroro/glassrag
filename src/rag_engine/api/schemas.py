"""Request and response bodies specific to the HTTP API.

Core engine models (documents, retrieval results, answers) are returned as-is; these schemas cover
requests, pagination and API-only resources.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from rag_engine.core.models import (
    CollectionInfo,
    Document,
    DocumentChunk,
    IngestionItemResult,
    MetadataFilter,
    RetrievalMode,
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


class RetrievalBody(_Body):
    query: str = Field(min_length=1, max_length=4000, examples=["How are API keys rotated?"])
    collection: str = Field(examples=["handbook"])
    top_k: int | None = Field(default=None, ge=1, le=200)
    mode: RetrievalMode | None = None
    filters: MetadataFilter | None = None
    rerank: bool | None = None
    candidate_k: int | None = Field(default=None, ge=1, le=1000)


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


class EvalRun(BaseModel):
    id: str
    set_id: str
    collection: str
    status: Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
    params: dict[str, Any]
    snapshot: dict[str, Any] | None
    total: int
    processed: int
    errors: int
    aggregates: dict[str, Any] | None
    error: dict[str, Any] | None
    created_at: str
    started_at: str | None
    finished_at: str | None


class EvalSetSummary(BaseModel):
    id: str
    collection: str
    name: str
    description: str | None
    item_count: int
    created_at: str
    latest_run: EvalRun | None = None


class EvalSetDetail(EvalSetSummary):
    items: list[dict[str, Any]]


class MissingDocument(BaseModel):
    source_key: str
    item_ids: list[str]


class EvalSetCreated(EvalSetSummary):
    missing_documents: list[MissingDocument]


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
    items: list[dict[str, Any]]
    limit: int
    offset: int
    next_offset: int | None
    total: int


class EvalComparison(BaseModel):
    base: str
    candidate: str
    set_id: str
    metric: str
    metrics: list[dict[str, Any]]
    snapshot_changes: list[dict[str, Any]]
    parameter_changes: list[dict[str, Any]]
    questions: dict[str, list[dict[str, Any]]]
    unscored: int
    skipped: int
    partial: dict[str, bool]
