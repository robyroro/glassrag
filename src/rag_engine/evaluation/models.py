"""Evaluation models shared by the evaluator's API and the Python client.

The evaluator stores and returns plain dictionaries; these models describe them. Optional fields
are absent from a response when the evaluator did not produce them (the API serializes with
``exclude_unset``), so a successful result has no ``error`` key and a failed one has no
``metrics``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rag_engine.core.models import AnswerStatus, MetadataFilter, RetrievalMode

RunStatus = Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EvalItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    question: str
    relevant: dict[str, int] = Field(default_factory=dict)
    answers: list[str] = Field(default_factory=list)
    answerable: bool = True


class RunParams(BaseModel):
    """One run's configuration. ``None`` leaves an option to the server's settings."""

    model_config = ConfigDict(extra="forbid")

    mode: RetrievalMode | None = None
    rerank: bool | None = None
    candidate_k: int | None = Field(default=None, ge=1, le=1000)
    filters: MetadataFilter | None = None
    k_values: list[int] = Field(default_factory=lambda: [1, 5, 10], min_length=1, max_length=6)
    answers: bool = False
    top_k: int | None = Field(default=None, ge=1, le=200)
    budget_tokens: int | None = Field(default=None, ge=64, le=200_000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)

    @field_validator("k_values")
    @classmethod
    def _distinct_k(cls, value: list[int]) -> list[int]:
        if any(k < 1 or k > 100 for k in value) or len(set(value)) != len(value):
            raise ValueError("k_values must be distinct integers from 1 to 100")
        return sorted(value)

    @model_validator(mode="after")
    def _generation_options_need_answers(self) -> RunParams:
        options = (self.top_k, self.budget_tokens, self.temperature, self.max_tokens)
        if not self.answers and any(option is not None for option in options):
            raise ValueError(
                "top_k, budget_tokens, temperature and max_tokens apply only when answers is true"
            )
        return self


class EvalError(_Model):
    code: str
    message: str


class ModelRef(_Model):
    provider: str
    model: str


class EvalSnapshot(_Model):
    collection_revision: int
    documents: int
    chunks: int
    embedding: ModelRef
    reranker: str | None
    generation: ModelRef | None
    rag_engine: str


class LatencySummary(_Model):
    mean_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    max_ms: float | None = None


class EvalAnswerSummary(_Model):
    answers: int
    answerable: int
    unanswerable: int
    scored_answers: int
    exact_match: float | None
    token_f1: float | None
    contains_answer: float | None
    contains_answer_when_answered: float | None
    citation_validity: float | None
    mean_citation_lexical_support: float | None
    low_support_citation_rate: float | None
    entailed_citation_rate: float | None = None
    unsupported_rate: float | None
    false_abstention_rate: float | None
    correct_abstention_rate: float | None
    mean_context_tokens: float | None
    prompt_tokens: int
    completion_tokens: int
    generation_latency: LatencySummary


class EvalAggregates(_Model):
    questions: int
    judged: int
    errors: int
    partial: bool
    retrieval: dict[str, float]
    latency: dict[str, LatencySummary]
    answers: EvalAnswerSummary | None = None


class EvalRun(_Model):
    id: str
    set_id: str
    collection: str
    status: RunStatus
    params: RunParams
    snapshot: EvalSnapshot | None
    total: int
    processed: int
    errors: int
    aggregates: EvalAggregates | None
    error: EvalError | None
    created_at: str
    started_at: str | None
    finished_at: str | None


class EvalSetSummary(_Model):
    id: str
    collection: str
    name: str
    description: str | None
    item_count: int
    created_at: str
    latest_run: EvalRun | None = None


class EvalSet(EvalSetSummary):
    items: list[EvalItem]


class MissingDocument(_Model):
    source_key: str
    item_ids: list[str]


class EvalSetCreated(EvalSetSummary):
    missing_documents: list[MissingDocument]


class RankedDocument(_Model):
    source_key: str
    document_id: str
    title: str
    score: float
    score_kind: str


class EvalCitation(_Model):
    marker: int
    source_key: str | None
    chunk_id: str
    lexical_support: float | None
    entailment: float | None = None
    entailed: bool | None = None


class EvalAnswerRecord(_Model):
    status: AnswerStatus
    text: str
    answerable: bool
    valid_citations: int
    invalid_citations: int
    context_tokens: int
    citation_lexical_support: list[float]
    citation_entailed: list[bool] = Field(default_factory=list)
    prompt_tokens: int
    completion_tokens: int
    generation_latency_ms: float | None
    exact_match: float | None = None
    token_f1: float | None = None
    contains_answer: float | None = None
    citations: list[EvalCitation] = Field(default_factory=list)


class EvalResult(_Model):
    """One question's result: ``error`` is set, or the retrieval fields are."""

    position: int
    item_id: str
    error: EvalError | None = None
    ranked_documents: list[RankedDocument] | None = None
    metrics: dict[str, float] | None = None
    first_relevant_rank: int | None = None
    retrieval_latency_ms: float | None = None
    stage_latency_ms: dict[str, float] | None = None
    missing_documents: list[str] | None = None
    answer: EvalAnswerRecord | None = None


class MetricChange(_Model):
    name: str
    base: float
    candidate: float
    difference: float
    higher_is_better: bool


class FieldChange(_Model):
    field: str
    base: Any
    candidate: Any


class ComparedQuestion(_Model):
    position: int
    item_id: str
    question: str
    base: float
    candidate: float
    difference: float


class ErroredQuestion(_Model):
    position: int
    item_id: str
    question: str
    base_error: EvalError | None
    candidate_error: EvalError | None


class QuestionGroups(_Model):
    regressed: list[ComparedQuestion]
    improved: list[ComparedQuestion]
    unchanged: list[ComparedQuestion]
    errors: list[ErroredQuestion]


class RunsPartial(_Model):
    base: bool
    candidate: bool


class EvalComparison(_Model):
    base: str
    candidate: str
    set_id: str
    metric: str
    metrics: list[MetricChange]
    snapshot_changes: list[FieldChange]
    parameter_changes: list[FieldChange]
    questions: QuestionGroups
    unscored: int
    skipped: int
    partial: RunsPartial
