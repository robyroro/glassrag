"""Models for API resources that the in-process engine does not have."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from rag_engine.core.models import IngestionItemResult
from rag_engine.evaluation.models import EvalResult


class _ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class Page[T](_ApiModel):
    """One page of a list; ``next_offset`` is None on the last page."""

    items: list[T]
    limit: int
    offset: int
    next_offset: int | None


class ResultPage(Page[EvalResult]):
    total: int


class IngestionJob(_ApiModel):
    id: str
    collection: str
    status: Literal["queued", "running", "completed", "failed"]
    total: int
    processed: int
    items: list[IngestionItemResult]
    created_at: str
    updated_at: str


class Health(_ApiModel):
    status: str
    version: str


class Readiness(_ApiModel):
    status: Literal["ready", "unavailable"]
    checks: dict[str, bool]


class EmbeddingModel(_ApiModel):
    provider: str
    model: str
    dimension: int


class RerankerModel(_ApiModel):
    model: str
    score_kind: str


class GenerationModel(_ApiModel):
    provider: str
    model: str
    remote: bool


class ModelInfo(_ApiModel):
    embedding: EmbeddingModel
    reranker: RerankerModel | None
    generation: GenerationModel | None


class UsageLimits(_ApiModel):
    rate_limit_per_minute: int | None
    max_concurrent_requests: int | None
    queries_per_day: int | None
    upload_bytes_per_day: int | None


class Usage(_ApiModel):
    """The caller's limits and today's usage (``GET /usage``); quotas reset at 00:00 UTC."""

    key: str | None
    day: str
    resets_at: datetime
    limits: UsageLimits
    used: dict[str, int]


class DeletedDocument(_ApiModel):
    document_id: str
    chunks_removed: int
