# Python SDK Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `rag_engine.client`, a typed `Client` and `AsyncClient` for every `/api/v1` endpoint (streaming queries and live evaluation included), with upload, wait and paging helpers, and type the evaluation responses in the API with models shared by the client.

**Architecture:** Each endpoint is described once in `client/_operations.py` as an `Operation` (method, path, parameters, body, uploads, parser). `_sync.py` and `_async.py` execute operations over `httpx.Client` and `httpx.AsyncClient`, sharing request IDs, retries and error mapping from `_transport.py`, the SSE parser from `_sse.py` and the stream state from `_stream.py`. Results are the engine's own models (`Answer`, `RetrievalResult`, `QueryEvent`, …), new API-only models in `client/models.py`, and new evaluation models in `evaluation/models.py`, which the API also uses as response models.

**Tech Stack:** Python 3.12+, httpx, pydantic 2.12+, FastAPI (tests and API models), pytest with the anyio plugin (installed with httpx) for async tests.

**Spec:** `docs/superpowers/specs/2026-12-02-python-sdk-design.md`.

---

## Conventions for every task

- Work on the branch `python-sdk`, not on `main`. Commit plans and code on the branch.
- Commits use the configured git identity, a short imperative subject, no co-author or tool trailers. LF line endings: `ruff format` enforces them for Python; write other files with LF.
- A task is done when `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q` pass. On a Windows checkout without `uv` on PATH, use `.venv/Scripts/ruff`, `.venv/Scripts/mypy` and `.venv/Scripts/python -m pytest`.
- mypy runs in strict mode on `rag_engine`; every function in `src/` is fully typed. Tests are not type-checked but follow the same style.
- `assert` is not allowed in `src/` (ruff S101); raise `RuntimeError` for internal invariants instead.
- Async tests use the anyio pytest plugin: mark them `@pytest.mark.anyio` and define an `anyio_backend` fixture returning `"asyncio"` in the module.
- In a class that defines a method named `list`, write the builtin as `builtins.list` in annotations (mypy resolves `list` to the method otherwise).

## Facts this plan relies on

- Routes live in `src/rag_engine/api/app.py` and `src/rag_engine/api/evaluation.py`, all under `/api/v1`. Paths, methods and bodies:
  - `GET /health` → `{status, version}`; `GET /health/ready` → `{status: "ready" | "unavailable", checks}` with 200, or 503 with the same body when unavailable; `GET /models` → `{embedding: {provider, model, dimension}, reranker: {model, score_kind} | null, generation: {provider, model, remote} | null}`; `GET /metrics` → an internal JSON object.
  - `GET /collections?limit=&offset=` (limit 1–500, default 100) → page of `CollectionInfo`; `POST /collections` `{"name"}` → 201 `CollectionInfo`; `GET /collections/{name}`; `DELETE /collections/{name}` → 204.
  - `GET /collections/{name}/documents?limit=&offset=` → page of `Document`; `GET …/documents/{id}` → `Document`; `GET …/documents/{id}/chunks` → `{items: [DocumentChunk]}`; `DELETE …/documents/{id}` → 200 `{document_id, chunks_removed}`.
  - `POST /ingestion` multipart: `collection`, optional `metadata` (a JSON object as a string), one or more `files`; `?wait=true` ingests synchronously and returns 200, otherwise 202. Both return the job `{id, collection, status: queued | running | completed | failed, total, processed, items: [IngestionItemResult], created_at, updated_at}`. `GET /ingestion/{id}` returns the job.
  - `POST /retrieval` JSON `{query, collection, top_k?, mode?, filters?, rerank?, candidate_k?}` → `RetrievalResult`.
  - `POST /query` JSON `{question, collection, top_k?, mode?, filters?, rerank?, budget_tokens?, temperature?, max_tokens?, stream}`. Without `stream` it returns an `Answer`. With `stream: true` it answers `text/event-stream`: `event: retrieval|context|delta|answer|error` lines, each followed by one `data:` line of JSON and a blank line; `delta` data is a JSON string; `error` data is `{code, message}`. Without a generation model it answers 503 `configuration_error` before streaming.
  - Evaluation, under `/collections/{name}`: `POST /eval-sets` multipart `name`, `description?`, `file` → 201; `GET /eval-sets?limit=&offset=`; `GET /eval-sets/{id}`; `DELETE /eval-sets/{id}` → 204; `POST /eval-sets/{id}/runs` JSON parameters → 202 run; `GET /eval-sets/{id}/runs?limit=&offset=`; `GET /eval-runs/compare?base=&candidate=&metric=`; `GET /eval-runs/{id}`; `GET /eval-runs/{id}/results?limit=&offset=&sort=&filter=errors` (limit ≤ 200, default 50; page carries `total`); `POST /eval-runs/{id}/cancel` → 202 run; `DELETE /eval-runs/{id}` → 204.
- Errors use `{"error": {"code", "message", "request_id", "details"?}}`. Responses echo `X-Request-ID`. Authentication accepts `Authorization: Bearer <key>` or `X-API-Key`. The server does not send `Retry-After` today; the client honours it if a proxy does.
- `rag_engine.core.models` imports only pydantic and the standard library. Its models use `ConfigDict(frozen=True, extra="forbid")`; `Model.model_validate(data, extra="ignore")` (pydantic ≥ 2.12) ignores unknown fields at every nesting level.
- `QueryEvent` is a frozen dataclass in `src/rag_engine/engine.py` (`type`, `data`); importing `rag_engine.engine` loads numpy.
- `EvalItem` lives in `src/rag_engine/evaluation/sets.py`; `RunParams` (with validators that sort `k_values` and reject generation options without `answers`) lives in `src/rag_engine/evaluation/live.py`.
- The evaluator returns plain dictionaries. Their shapes: a result is `{position, item_id, error: {code, message}}` or `{position, item_id, ranked_documents, metrics, first_relevant_rank, retrieval_latency_ms, stage_latency_ms, missing_documents, answer?}`; `answer` holds `status, text, answerable, valid_citations, invalid_citations, context_tokens, citation_lexical_support, prompt_tokens, completion_tokens, generation_latency_ms, exact_match?, token_f1?, contains_answer?, citations`. Aggregates: `questions, judged, errors, partial, retrieval, latency` (each latency entry `{mean_ms, p50_ms, p95_ms, max_ms}` or `{}`), and `answers` for answer runs. Keys that are absent must stay absent in API responses: the console tests `"error" in result`.
- Test helpers: `tests/helpers.py` provides `make_engine(tmp_path, generator=...)` (hashing embedder, in-memory vectors) and `FakeGenerator(respond)` where `respond` is a string or a callable over the chat messages (each has `.content`). `tests/integration/test_evaluation_api.py` has `serve(tmp_path, generator=None, **api)` yielding `(TestClient, RAGEngine)`, `seed(client)` creating collection `docs` with `errors.md` and `timeouts.md` and uploading a two-question set, `start(client, set_id, **params)`, `BASE = "/api/v1/collections/docs"`, and `hash_key` from `rag_engine.api.security`. FastAPI's `TestClient` is an `httpx.Client` whose base URL is `http://testserver`; it runs background tasks before returning, so jobs and runs started through it have finished when the call returns.
- `GenerationError("fake", "timeout", "the model timed out")` from `rag_engine.core.errors` makes one question of an answer run fail.

## File structure

| File | Responsibility |
|---|---|
| `src/rag_engine/core/models.py` (modify) | `QueryEvent` moves here |
| `src/rag_engine/engine.py`, `src/rag_engine/__init__.py` (modify) | import and export `QueryEvent` from its new home |
| `pyproject.toml`, `uv.lock` (modify) | `pydantic>=2.12,<3` |
| `src/rag_engine/evaluation/models.py` (create) | `EvalItem`, `RunParams` (moved) and the evaluation response models |
| `src/rag_engine/evaluation/sets.py`, `src/rag_engine/evaluation/live.py` (modify) | import `EvalItem` and `RunParams` from `models.py` |
| `src/rag_engine/api/schemas.py`, `src/rag_engine/api/evaluation.py` (modify) | evaluation response models from `evaluation/models.py`; responses keep only the keys the evaluator produced |
| `src/rag_engine/client/__init__.py` (create) | public exports |
| `src/rag_engine/client/errors.py` (create) | `ClientError`, `ApiError`, `TransportError`, `StreamError`, `WaitTimeoutError` |
| `src/rag_engine/client/models.py` (create) | `Page`, `ResultPage`, `IngestionJob`, `Health`, `Readiness`, `ModelInfo` and its parts, `DeletedDocument` |
| `src/rag_engine/client/_transport.py` (create) | headers, request IDs, retry policy, error mapping |
| `src/rag_engine/client/_operations.py` (create) | `Operation`, parsers, one function per endpoint |
| `src/rag_engine/client/_uploads.py` (create) | multipart parts from paths, tuples and open files |
| `src/rag_engine/client/_sse.py` (create) | incremental SSE parser |
| `src/rag_engine/client/_stream.py` (create) | turns server events into `QueryEvent`s and errors |
| `src/rag_engine/client/_sync.py` (create) | `Client`, its namespaces, `QueryStream` |
| `src/rag_engine/client/_async.py` (create) | `AsyncClient`, its namespaces, `AsyncQueryStream` |
| `tests/unit/test_sdk_*.py`, `tests/integration/test_sdk.py` (create) | tests |
| `docs/guides/python-sdk.md`, `examples/sdk_quickstart.py` (create); `README.md`, `CHANGELOG.md`, `ROADMAP.md`, the spec (modify) | docs |

---

### Task 1: `QueryEvent` in the core models, pydantic 2.12

**Files:**
- Modify: `src/rag_engine/core/models.py`, `src/rag_engine/engine.py`, `src/rag_engine/__init__.py`, `pyproject.toml`, `uv.lock`
- Create: `tests/unit/test_sdk_foundations.py`

- [ ] **Step 1: Write the failing test**

Create `tests/unit/test_sdk_foundations.py`:

```python
"""Foundations the SDK relies on: QueryEvent in the core models, lenient parsing."""

from __future__ import annotations

from datetime import UTC, datetime

from rag_engine.core.models import CollectionInfo, QueryEvent


def test_query_event_lives_in_the_core_models() -> None:
    from rag_engine.engine import QueryEvent as FromEngine

    assert FromEngine is QueryEvent
    event = QueryEvent("delta", "text")
    assert (event.type, event.data) == ("delta", "text")


def test_unknown_fields_are_ignored_on_request() -> None:
    data = {
        "name": "h",
        "embedding_provider": "hashing",
        "embedding_model": "m",
        "dimension": 3,
        "metric": "cosine",
        "created_at": datetime(2026, 12, 2, tzinfo=UTC).isoformat(),
        "added_by_a_newer_server": True,
    }
    assert CollectionInfo.model_validate(data, extra="ignore").name == "h"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/unit/test_sdk_foundations.py -q`
Expected: FAIL with `ImportError: cannot import name 'QueryEvent' from 'rag_engine.core.models'`.

- [ ] **Step 3: Move `QueryEvent`**

In `src/rag_engine/core/models.py`, add `from dataclasses import dataclass` to the imports and append:

```python
@dataclass(frozen=True)
class QueryEvent:
    """A streaming event: ``retrieval``, ``context``, ``delta``, or the final ``answer``."""

    type: Literal["retrieval", "context", "delta", "answer"]
    data: Any
```

In `src/rag_engine/engine.py`, delete the `QueryEvent` dataclass and add `QueryEvent` to the existing `from rag_engine.core.models import (...)` list; ruff reports any import left unused (for example `Literal`), remove those. In `src/rag_engine/__init__.py`, change the `TYPE_CHECKING` import and the `_EXPORTS` entry for `QueryEvent` to `rag_engine.core.models`.

- [ ] **Step 4: Raise the pydantic floor**

In `pyproject.toml`, change `"pydantic>=2.9,<3"` to `"pydantic>=2.12,<3"`. In `uv.lock`, in the `rag-engine` package's `requires-dist` list, change `{ name = "pydantic", specifier = ">=2.9,<3" }` to `{ name = "pydantic", specifier = ">=2.12,<3" }` (the locked version, 2.14.4, already satisfies it; `uv` is not needed for this edit).

- [ ] **Step 5: Run the checks**

Run: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/rag_engine/core/models.py src/rag_engine/engine.py src/rag_engine/__init__.py pyproject.toml uv.lock tests/unit/test_sdk_foundations.py
git commit -m "Move QueryEvent to the core models and require pydantic 2.12"
```

---

### Task 2: Typed evaluation models in the API

**Files:**
- Create: `src/rag_engine/evaluation/models.py`
- Modify: `src/rag_engine/evaluation/sets.py`, `src/rag_engine/evaluation/live.py`, `src/rag_engine/api/schemas.py`, `src/rag_engine/api/evaluation.py`, `tests/integration/test_evaluation_api.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/integration/test_evaluation_api.py` (add `from rag_engine.core.errors import GenerationError` and `from rag_engine.evaluation.live import LiveEvaluator` to its imports):

```python
def _json(value: Any) -> Any:
    return json.loads(json.dumps(value))


def test_typed_responses_keep_exactly_what_the_evaluator_produced(tmp_path: Path) -> None:
    def respond(messages: Any) -> str:
        if any("What does ETIMEDOUT mean?" in m.content for m in messages):
            raise GenerationError("fake", "timeout", "the model timed out")
        return "Reset [1]."

    with serve(tmp_path, generator=FakeGenerator(respond)) as (client, rag):
        set_id = seed(client)
        first = start(client, set_id)
        second = start(client, set_id, answers=True)
        evaluator = LiveEvaluator(rag)

        run = client.get(f"{BASE}/eval-runs/{second['id']}").json()
        assert run == _json(evaluator.require_run("docs", second["id"]))
        assert run["aggregates"]["answers"]["scored_answers"] == 0

        page = client.get(f"{BASE}/eval-runs/{second['id']}/results").json()
        assert page["items"] == _json(evaluator.results("docs", second["id"]))
        ok, failed = page["items"]
        assert "error" not in ok and "answer" in ok
        assert failed["error"]["code"] == "generation_error" and "metrics" not in failed

        detail = client.get(f"{BASE}/eval-sets/{set_id}").json()
        latest = evaluator.list_runs("docs", set_id, 1, 0)[0]
        assert detail == _json(evaluator.require_set("docs", set_id) | {"latest_run": latest})
        sets = client.get(f"{BASE}/eval-sets").json()["items"]
        assert sets == _json(evaluator.list_sets("docs", 100, 0))
        runs = client.get(f"{BASE}/eval-sets/{set_id}/runs").json()["items"]
        assert runs == _json(evaluator.list_runs("docs", set_id, 100, 0))

        comparison = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        ).json()
        assert comparison == _json(evaluator.compare("docs", first["id"], second["id"], None))


def test_openapi_describes_the_evaluation_payloads(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in ("EvalRun", "EvalAggregates", "EvalResult", "EvalComparison", "EvalSet"):
        assert name in schemas, name
    assert any(name.startswith("RunParams") for name in schemas)
    assert schemas["EvalRun"]["properties"]["status"]["enum"] == [
        "queued",
        "running",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
    ]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_evaluation_api.py -q -k "typed_responses or openapi_describes"`
Expected: the OpenAPI test FAILS (`EvalAggregates` is missing). The first test may already pass, because responses are untyped today; it guards the change.

- [ ] **Step 3: Create the models**

Create `src/rag_engine/evaluation/models.py`. Move the `EvalItem` class from `sets.py` and the `RunParams` class (with its two validators) from `live.py` into it unchanged, then add the response models:

```python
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


# class EvalItem ...  (moved from sets.py, unchanged)
# class RunParams ...  (moved from live.py, unchanged)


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


class EvalAnswerRecord(_Model):
    status: AnswerStatus
    text: str
    answerable: bool
    valid_citations: int
    invalid_citations: int
    context_tokens: int
    citation_lexical_support: list[float]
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
```

Keep `EvalItem` and `RunParams` above the response models, since `EvalSet` and `EvalRun` refer to them. `EvalItem` keeps its own `model_config`; `RunParams` keeps `ConfigDict(extra="forbid")` (it is a request body, so it stays mutable as before). Drop from the import line anything ruff reports as unused.

- [ ] **Step 4: Import the moved classes where they were**

In `src/rag_engine/evaluation/sets.py`, delete the `EvalItem` class and add `from rag_engine.evaluation.models import EvalItem`. In `src/rag_engine/evaluation/live.py`, delete the `RunParams` class and add `from rag_engine.evaluation.models import RunParams`. Both names stay importable from their old modules, so existing imports keep working. Remove imports ruff reports as unused (for example `Field`, `field_validator`, `model_validator`, `ConfigDict`, `RetrievalMode`, `MetadataFilter` in `live.py`).

- [ ] **Step 5: Use the models in the API**

In `src/rag_engine/api/schemas.py`, delete the classes `EvalRun`, `EvalSetSummary`, `EvalSetDetail`, `MissingDocument`, `EvalSetCreated` and `EvalComparison`, and replace the three page classes and the deleted ones with:

```python
from rag_engine.evaluation.models import (
    EvalComparison,
    EvalResult,
    EvalRun,
    EvalSet,
    EvalSetCreated,
    EvalSetSummary,
)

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
```

Place the import with the module's other imports; ruff removes the names `schemas.py` does not use itself. `api/evaluation.py` imports `EvalComparison`, `EvalRun` and `EvalSetCreated` from `rag_engine.evaluation.models` instead of `schemas.py`, and `live.py` imports `EvalItem` from `models.py` too (mypy rejects re-exported names).

In `src/rag_engine/api/evaluation.py`:

1. Change `from rag_engine.evaluation.live import LiveEvaluator, RunParams` to import `LiveEvaluator` from `live` and `RunParams` from `rag_engine.evaluation.models`.
2. Add `response_model_exclude_unset=True` to every route decorator that has a `response_model` (`create_eval_set`, `list_eval_sets`, `get_eval_set`, `start_eval_run`, `list_eval_runs`, `compare_eval_runs`, `get_eval_run`, `list_eval_results`, `cancel_eval_run`). The routes return dictionaries, so a field is "set" exactly when the evaluator produced its key; absent keys stay absent instead of becoming `null`.

- [ ] **Step 6: Run the checks**

Run: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q`
Expected: all pass, including every existing evaluation test. A response validation error (HTTP 500 in a test) means a model differs from what the evaluator produces; fix the model, not the evaluator.

- [ ] **Step 7: Commit**

```bash
git add src/rag_engine/evaluation/models.py src/rag_engine/evaluation/sets.py src/rag_engine/evaluation/live.py src/rag_engine/api/schemas.py src/rag_engine/api/evaluation.py tests/integration/test_evaluation_api.py
git commit -m "Describe evaluation responses with typed models"
```

---

### Task 3: Client errors, API models and transport rules

**Files:**
- Create: `src/rag_engine/client/__init__.py`, `src/rag_engine/client/errors.py`, `src/rag_engine/client/models.py`, `src/rag_engine/client/_transport.py`, `tests/unit/test_sdk_transport.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_transport.py`:

```python
"""Client errors, API-only models, headers, retry delays and error mapping."""

from __future__ import annotations

import httpx
import pytest

from rag_engine.client._transport import (
    default_headers,
    error_from_response,
    retry_delay,
    should_retry_status,
)
from rag_engine.client.errors import ApiError, ClientError, StreamError, TransportError
from rag_engine.client.models import IngestionJob, ModelInfo, Page
from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import CollectionInfo

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
    "document_count": 1,
    "chunk_count": 2,
}


def test_headers_carry_the_key_from_the_argument_or_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RAG_ENGINE_API_KEY", raising=False)
    assert "Authorization" not in default_headers(None, None)
    assert default_headers("k1", {"X-Extra": "1"})["Authorization"] == "Bearer k1"
    assert default_headers("k1", {"X-Extra": "1"})["X-Extra"] == "1"
    monkeypatch.setenv("RAG_ENGINE_API_KEY", "from-env")
    assert default_headers(None, None)["Authorization"] == "Bearer from-env"
    assert default_headers("explicit", None)["Authorization"] == "Bearer explicit"
    assert default_headers(None, None)["User-Agent"].startswith("rag-engine-client/")


def test_retry_rules() -> None:
    assert [should_retry_status(s) for s in (429, 500, 502, 503, 504, 404)] == [
        True,
        False,
        True,
        True,
        True,
        False,
    ]
    assert [retry_delay(n, None) for n in range(4)] == [0.5, 1.0, 2.0, 4.0]
    limited = httpx.Response(429, headers={"Retry-After": "3"})
    assert retry_delay(0, limited) == 3.0
    assert retry_delay(0, httpx.Response(429, headers={"Retry-After": "100"})) == 30.0
    assert retry_delay(1, httpx.Response(429, headers={"Retry-After": "soon"})) == 1.0
    assert retry_delay(0, httpx.Response(503, headers={"Retry-After": "3"})) == 0.5


def test_error_envelope_becomes_an_api_error() -> None:
    response = httpx.Response(
        422,
        json={
            "error": {
                "code": "eval_set_rejected",
                "message": "the evaluation set was rejected",
                "request_id": "from-body",
                "details": [{"line": 2, "message": "question must not be blank"}],
            }
        },
        headers={"X-Request-ID": "from-header"},
    )
    error = error_from_response(response, "sent")
    assert (error.status, error.code, error.request_id) == (422, "eval_set_rejected", "from-body")
    assert error.details == [{"line": 2, "message": "question must not be blank"}]
    assert str(error) == "422 eval_set_rejected: the evaluation set was rejected (request from-body)"


def test_a_body_without_the_envelope_is_an_http_error() -> None:
    response = httpx.Response(502, text="<html>bad gateway</html>", headers={"X-Request-ID": "h"})
    error = error_from_response(response, "sent")
    assert (error.status, error.code, error.request_id) == (502, "http_error", "h")
    assert error.message == "the server answered 502 Bad Gateway"
    assert error_from_response(httpx.Response(500, text="x"), "sent").request_id == "sent"


def test_error_hierarchy() -> None:
    assert issubclass(ApiError, ClientError) and issubclass(ClientError, RagEngineError)
    assert issubclass(StreamError, ApiError) and issubclass(TransportError, ClientError)
    stream = StreamError("stream_incomplete", "ended early", request_id="r", text="par")
    assert (stream.status, stream.code, stream.text, stream.retrieval) == (
        200,
        "stream_incomplete",
        "par",
        None,
    )


def test_api_models_ignore_unknown_fields_when_asked() -> None:
    page = Page[CollectionInfo].model_validate(
        {"items": [COLLECTION | {"new": 1}], "limit": 1, "offset": 0, "next_offset": 1, "x": 2},
        extra="ignore",
    )
    assert page.items[0].name == "h" and page.next_offset == 1
    job = IngestionJob.model_validate(
        {
            "id": "j",
            "collection": "h",
            "status": "completed",
            "total": 0,
            "processed": 0,
            "items": [],
            "created_at": "t",
            "updated_at": "t",
        },
        extra="ignore",
    )
    assert job.status == "completed"
    info = ModelInfo.model_validate(
        {
            "embedding": {"provider": "hashing", "model": "m", "dimension": 256},
            "reranker": None,
            "generation": {"provider": "fake", "model": "f", "remote": False},
        }
    )
    assert info.generation is not None and info.generation.remote is False
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_transport.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'rag_engine.client'`.

- [ ] **Step 3: Write the package marker and the errors**

Create `src/rag_engine/client/__init__.py` with only a docstring for now (Task 9 adds the exports):

```python
"""Python client for the rag-engine REST API."""
```

Create `src/rag_engine/client/errors.py`:

```python
"""Errors raised by the client. All derive from RagEngineError, like the engine's own errors."""

from __future__ import annotations

from typing import Any

from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import AssembledContext, RetrievalResult


class ClientError(RagEngineError):
    """Base class for errors the client raises."""

    code = "client_error"


class ApiError(ClientError):
    """The server answered with an error status (or an error event in a stream)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details

    def __str__(self) -> str:
        suffix = f" (request {self.request_id})" if self.request_id else ""
        return f"{self.status} {self.code}: {self.message}{suffix}"


class TransportError(ClientError):
    """The server could not be reached or did not answer in time."""

    code = "transport_error"

    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        super().__init__(message)
        self.request_id = request_id


class StreamError(ApiError):
    """A streamed answer failed after it started; carries what had arrived.

    ``status`` is 200: the HTTP response itself succeeded.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        retrieval: RetrievalResult | None = None,
        context: AssembledContext | None = None,
        text: str = "",
    ) -> None:
        super().__init__(200, code, message, request_id=request_id)
        self.retrieval = retrieval
        self.context = context
        self.text = text


class WaitTimeoutError(ClientError):
    """A job or run did not finish within the time given to ``wait``."""

    code = "wait_timeout"

    def __init__(self, message: str, last: Any) -> None:
        super().__init__(message)
        self.last = last
```

- [ ] **Step 4: Write the API models**

Create `src/rag_engine/client/models.py`:

```python
"""Models for API resources that the in-process engine does not have."""

from __future__ import annotations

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


class DeletedDocument(_ApiModel):
    document_id: str
    chunks_removed: int
```

- [ ] **Step 5: Write the transport rules**

Create `src/rag_engine/client/_transport.py`:

```python
"""Rules shared by the sync and async clients: headers, request IDs, retries, errors."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping

import httpx

from rag_engine import __version__
from rag_engine.client.errors import ApiError

API_PREFIX = "/api/v1"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
API_KEY_ENV = "RAG_ENGINE_API_KEY"
RETRY_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRY_AFTER = 30.0


def new_request_id() -> str:
    return secrets.token_hex(16)


def default_headers(api_key: str | None, extra: Mapping[str, str] | None) -> dict[str, str]:
    """Headers sent with every request; the key falls back to RAG_ENGINE_API_KEY."""
    key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
    headers = {"User-Agent": f"rag-engine-client/{__version__}", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    headers.update(extra or {})
    return headers


def should_retry_status(status: int) -> bool:
    return status in RETRY_STATUSES


def backoff(attempt: int) -> float:
    """0.5 s, 1 s, 2 s, ... capped at 8 s."""
    return min(0.5 * 2.0**attempt, 8.0)


def retry_delay(attempt: int, response: httpx.Response | None) -> float:
    """How long to wait before retry ``attempt`` (0-based); 429 honours Retry-After seconds."""
    if response is not None and response.status_code == 429:
        header = response.headers.get("Retry-After")
        if header is not None:
            try:
                return min(max(float(header), 0.0), MAX_RETRY_AFTER)
            except ValueError:
                pass
    return backoff(attempt)


def response_request_id(response: httpx.Response, sent: str) -> str:
    return str(response.headers.get("X-Request-ID") or sent)


def error_from_response(response: httpx.Response, sent_request_id: str) -> ApiError:
    """Build an ApiError from the error envelope, or from the status line without one.

    A streamed response must be read before this is called.
    """
    request_id = response_request_id(response, sent_request_id)
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if (
        isinstance(error, dict)
        and isinstance(error.get("code"), str)
        and isinstance(error.get("message"), str)
    ):
        details = error.get("details")
        return ApiError(
            response.status_code,
            error["code"],
            error["message"],
            request_id=error.get("request_id") or request_id,
            details=details if isinstance(details, list) else None,
        )
    reason = response.reason_phrase or "Error"
    return ApiError(
        response.status_code,
        "http_error",
        f"the server answered {response.status_code} {reason}",
        request_id=request_id,
    )
```

- [ ] **Step 6: Run the checks**

Run: `uv run pytest tests/unit/test_sdk_transport.py -q`, then the full set: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/rag_engine/client tests/unit/test_sdk_transport.py
git commit -m "Add the client's errors, API models and transport rules"
```

---
### Task 4: Uploads, the SSE parser and the stream state

**Files:**
- Create: `src/rag_engine/client/_uploads.py`, `src/rag_engine/client/_sse.py`, `src/rag_engine/client/_stream.py`, `tests/unit/test_sdk_streams_uploads.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_streams_uploads.py`:

```python
"""Multipart parts, the incremental SSE parser and the query stream state."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from rag_engine.client._sse import ServerEvent, SseParser
from rag_engine.client._stream import StreamState
from rag_engine.client._uploads import multipart
from rag_engine.client.errors import StreamError


def test_parts_from_paths_tuples_and_open_files(tmp_path: Path) -> None:
    path = tmp_path / "errors.md"
    path.write_bytes(b"# Errors")
    named = io.BytesIO(b"a,b")
    named.name = str(tmp_path / "table.csv")
    files = [("files", path), ("files", ("notes.unknownext", b"hi")), ("files", named)]
    with multipart(files) as parts:
        names = [(field, name) for field, (name, _content, _kind) in parts]
        kinds = [kind for _field, (_name, _content, kind) in parts]
        opened = parts[0][1][1]
        assert not opened.closed  # type: ignore[union-attr]
    assert names == [("files", "errors.md"), ("files", "notes.unknownext"), ("files", "table.csv")]
    # Types come from the platform's MIME table; the server picks the parser by extension.
    assert kinds[1] == "application/octet-stream"
    assert opened.closed  # type: ignore[union-attr]
    assert not named.closed  # the caller's file stays open


def test_bytes_and_nameless_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="pass \\(name, data\\)"), multipart([("files", b"x")]):
        pass
    with pytest.raises(ValueError, match="needs a name"), multipart([("files", io.BytesIO(b"x"))]):
        pass


def test_paths_opened_before_a_refusal_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"a")
    handles: list[io.BufferedReader] = []
    real_open = Path.open

    def spy(self: Path, *args: object, **kwargs: object) -> io.BufferedReader:
        handle = real_open(self, *args, **kwargs)  # type: ignore[call-overload]
        handles.append(handle)
        return handle  # type: ignore[no-any-return]

    monkeypatch.setattr(Path, "open", spy)
    with pytest.raises(TypeError), multipart([("files", path), ("files", b"raw")]):
        pass
    assert len(handles) == 1 and handles[0].closed


def test_sse_events_split_across_chunks() -> None:
    parser = SseParser()
    chunks = ["event: re", "trieval\ndata: {\"a\"", ": 1}\n", "\n: comment\n\nevent: delta\r", "\ndata: \"x\"\n\n"]
    events = [event for chunk in chunks for event in parser.feed(chunk)]
    assert events == [ServerEvent("retrieval", '{"a": 1}'), ServerEvent("delta", '"x"')]


def test_sse_multiline_data_and_defaults() -> None:
    parser = SseParser()
    events = parser.feed("data: one\ndata:two\nid: 7\nretry: 10\n\n\n")
    assert events == [ServerEvent("message", "one\ntwo")]


def _event(kind: str, data: object) -> ServerEvent:
    return ServerEvent(kind, json.dumps(data))


def test_stream_state_collects_text_and_reports_errors_with_it() -> None:
    state = StreamState("r1")
    first = state.handle(_event("delta", "Hel"))
    assert first is not None and (first.type, first.data) == ("delta", "Hel")
    state.handle(_event("delta", "lo"))
    assert state.handle(_event("progress", {})) is None  # unknown events are skipped
    with pytest.raises(StreamError) as caught:
        state.handle(_event("error", {"code": "generation_error", "message": "the model timed out"}))
    error = caught.value
    assert (error.code, error.message, error.text, error.request_id) == (
        "generation_error",
        "the model timed out",
        "Hello",
        "r1",
    )


def test_a_stream_without_its_answer_is_incomplete() -> None:
    state = StreamState(None)
    state.handle(_event("delta", "partial"))
    with pytest.raises(StreamError) as caught:
        state.finish()
    assert caught.value.code == "stream_incomplete" and caught.value.text == "partial"
    with pytest.raises(StreamError) as invalid:
        state.handle(ServerEvent("delta", "not json"))
    assert invalid.value.code == "invalid_event"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_streams_uploads.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'rag_engine.client._sse'`.

- [ ] **Step 3: Write the uploads**

Create `src/rag_engine/client/_uploads.py`:

```python
"""Multipart parts from paths, ``(name, data)`` tuples and open binary files."""

from __future__ import annotations

import mimetypes
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

FileInput = str | os.PathLike[str] | tuple[str, bytes | BinaryIO] | BinaryIO
Part = tuple[str, tuple[str, bytes | BinaryIO, str]]


def _part(field: str, file: FileInput, opened: list[BinaryIO]) -> Part:
    content: bytes | BinaryIO
    if isinstance(file, bytes | bytearray):
        raise TypeError("bytes need a file name: pass (name, data)")
    if isinstance(file, str | os.PathLike):
        path = Path(file)
        handle = path.open("rb")
        opened.append(handle)
        name, content = path.name, handle
    elif isinstance(file, tuple):
        name, content = file
    else:
        raw = getattr(file, "name", None)
        if not isinstance(raw, str) or not raw:
            raise ValueError("an open file needs a name; pass (name, file) instead")
        name, content = Path(raw).name, file
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return field, (name, content, kind)


@contextmanager
def multipart(uploads: Sequence[tuple[str, FileInput]]) -> Iterator[list[Part]]:
    """Yield httpx ``files=`` parts; files opened from paths are closed afterwards."""
    opened: list[BinaryIO] = []
    try:
        yield [_part(field, file, opened) for field, file in uploads]
    finally:
        for handle in opened:
            handle.close()
```

The content type is only a hint: the server chooses the parser by extension (`ingestion/detect.py`) and uses the type only for files without one.

- [ ] **Step 4: Write the SSE parser**

Create `src/rag_engine/client/_sse.py`:

```python
"""Incremental parser for ``text/event-stream`` (the WHATWG server-sent events format)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_LINE_END = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class ServerEvent:
    event: str
    data: str


class SseParser:
    """Feed decoded text as it arrives; complete events come back in order.

    ``id`` and ``retry`` fields and comment lines are ignored. An event left incomplete when
    the stream ends is dropped, as the format specifies.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._event = ""
        self._data: list[str] = []

    def feed(self, text: str) -> list[ServerEvent]:
        data = self._buffer + text
        # A trailing "\r" may be the first half of "\r\n"; keep it for the next chunk.
        hold = data.endswith("\r")
        if hold:
            data = data[:-1]
        lines = _LINE_END.split(data)
        self._buffer = lines.pop() + ("\r" if hold else "")
        events: list[ServerEvent] = []
        for line in lines:
            event = self._line(line)
            if event is not None:
                events.append(event)
        return events

    def _line(self, line: str) -> ServerEvent | None:
        if line == "":
            if not self._data:
                self._event = ""
                return None
            event = ServerEvent(self._event or "message", "\n".join(self._data))
            self._event, self._data = "", []
            return event
        if line.startswith(":"):
            return None
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
        return None
```

- [ ] **Step 5: Write the stream state**

Create `src/rag_engine/client/_stream.py`:

```python
"""Turn the server's query events into QueryEvents, and failures into StreamError."""

from __future__ import annotations

import json
from typing import Any, Literal, cast

from rag_engine.client._sse import ServerEvent
from rag_engine.client.errors import StreamError
from rag_engine.core.models import Answer, AssembledContext, QueryEvent, RetrievalResult

EventType = Literal["retrieval", "context", "delta", "answer"]


class StreamState:
    """What a query stream has delivered so far; shared by the sync and async clients."""

    def __init__(self, request_id: str | None) -> None:
        self.request_id = request_id
        self.retrieval: RetrievalResult | None = None
        self.context: AssembledContext | None = None
        self.answer: Answer | None = None
        self._text: list[str] = []

    @property
    def text(self) -> str:
        return "".join(self._text)

    def handle(self, event: ServerEvent) -> QueryEvent | None:
        """Parse one server event; None for event types this client does not know."""
        if event.event == "error":
            payload = self._loads(event.data)
            body = payload if isinstance(payload, dict) else {}
            raise self.error(
                str(body.get("code") or "stream_error"), str(body.get("message") or event.data)
            )
        value: Any
        if event.event == "retrieval":
            self.retrieval = RetrievalResult.model_validate(self._loads(event.data), extra="ignore")
            value = self.retrieval
        elif event.event == "context":
            self.context = AssembledContext.model_validate(self._loads(event.data), extra="ignore")
            value = self.context
        elif event.event == "delta":
            value = str(self._loads(event.data))
            self._text.append(value)
        elif event.event == "answer":
            self.answer = Answer.model_validate(self._loads(event.data), extra="ignore")
            value = self.answer
        else:
            return None
        return QueryEvent(cast(EventType, event.event), value)

    def error(self, code: str, message: str) -> StreamError:
        return StreamError(
            code,
            message,
            request_id=self.request_id,
            retrieval=self.retrieval,
            context=self.context,
            text=self.text,
        )

    def finish(self) -> Answer:
        if self.answer is None:
            raise self.error("stream_incomplete", "the stream ended before the final answer")
        return self.answer

    def _loads(self, data: str) -> Any:
        try:
            return json.loads(data)
        except ValueError as exc:
            raise self.error(
                "invalid_event", f"the server sent an event that is not JSON: {data[:80]!r}"
            ) from exc
```

- [ ] **Step 6: Run the checks**

Run: `uv run pytest tests/unit/test_sdk_streams_uploads.py -q`, then the full set.
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/rag_engine/client/_uploads.py src/rag_engine/client/_sse.py src/rag_engine/client/_stream.py tests/unit/test_sdk_streams_uploads.py
git commit -m "Add the client's uploads, SSE parser and stream state"
```

---

### Task 5: Operations

**Files:**
- Create: `src/rag_engine/client/_operations.py`, `tests/unit/test_sdk_operations.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_operations.py`:

```python
"""Each endpoint's request, described once, and how responses are read."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from rag_engine.client import _operations as ops
from rag_engine.client.errors import ApiError

CASES: list[tuple[ops.Operation[Any], str, str, Any, Any, bool]] = [
    (ops.health(), "GET", "/health", None, None, True),
    (ops.ready(), "GET", "/health/ready", None, None, False),
    (ops.models(), "GET", "/models", None, None, True),
    (ops.metrics(), "GET", "/metrics", None, None, True),
    (ops.list_collections(10, 20), "GET", "/collections", {"limit": 10, "offset": 20}, None, True),
    (ops.get_collection("a b/c"), "GET", "/collections/a%20b%2Fc", None, None, True),
    (ops.create_collection("h"), "POST", "/collections", None, {"name": "h"}, False),
    (ops.delete_collection("h"), "DELETE", "/collections/h", None, None, False),
    (ops.list_documents("h", 5, 0), "GET", "/collections/h/documents", {"limit": 5, "offset": 0}, None, True),
    (ops.get_document("h", "d1"), "GET", "/collections/h/documents/d1", None, None, True),
    (ops.list_chunks("h", "d1"), "GET", "/collections/h/documents/d1/chunks", None, None, True),
    (ops.delete_document("h", "d1"), "DELETE", "/collections/h/documents/d1", None, None, False),
    (ops.ingestion_job("j1"), "GET", "/ingestion/j1", None, None, True),
    (
        ops.retrieve("q", "h", {"top_k": 3, "mode": None}),
        "POST",
        "/retrieval",
        None,
        {"query": "q", "collection": "h", "top_k": 3},
        False,
    ),
    (
        ops.query("q", "h", {"temperature": 0.2}),
        "POST",
        "/query",
        None,
        {"question": "q", "collection": "h", "temperature": 0.2, "stream": False},
        False,
    ),
    (ops.list_sets("h", 500, 0), "GET", "/collections/h/eval-sets", {"limit": 500, "offset": 0}, None, True),
    (ops.get_set("h", "s1"), "GET", "/collections/h/eval-sets/s1", None, None, True),
    (ops.delete_set("h", "s1"), "DELETE", "/collections/h/eval-sets/s1", None, None, False),
    (
        ops.start_run("h", "s1", {"mode": "dense", "answers": False}),
        "POST",
        "/collections/h/eval-sets/s1/runs",
        None,
        {"mode": "dense", "answers": False},
        False,
    ),
    (ops.list_runs("h", "s1", 100, 0), "GET", "/collections/h/eval-sets/s1/runs", {"limit": 100, "offset": 0}, None, True),
    (ops.get_run("h", "r1"), "GET", "/collections/h/eval-runs/r1", None, None, True),
    (ops.cancel_run("h", "r1"), "POST", "/collections/h/eval-runs/r1/cancel", None, None, False),
    (ops.delete_run("h", "r1"), "DELETE", "/collections/h/eval-runs/r1", None, None, False),
    (
        ops.results("h", "r1", "ndcg@10", True, 200, 400),
        "GET",
        "/collections/h/eval-runs/r1/results",
        {"limit": 200, "offset": 400, "sort": "ndcg@10", "filter": "errors"},
        None,
        True,
    ),
    (
        ops.compare("h", "a", "b", None),
        "GET",
        "/collections/h/eval-runs/compare",
        {"base": "a", "candidate": "b"},
        None,
        True,
    ),
]


@pytest.mark.parametrize(("op", "method", "path", "params", "body", "retry"), CASES)
def test_operations_build_the_documented_requests(
    op: ops.Operation[Any], method: str, path: str, params: Any, body: Any, retry: bool
) -> None:
    assert (op.method, op.path, op.params, op.json, op.retry) == (method, path, params, body, retry)


def test_uploads_carry_form_fields_and_files() -> None:
    op = ops.upload("h", [("a.md", b"a"), ("b.md", b"b")], {"team": "net"}, wait=True)
    assert (op.method, op.path, op.params) == ("POST", "/ingestion", {"wait": "true"})
    assert op.data == {"collection": "h", "metadata": json.dumps({"team": "net"})}
    assert [field for field, _ in op.uploads] == ["files", "files"]
    assert ops.upload("h", [("a.md", b"a")], None, wait=False).params is None
    with pytest.raises(ValueError, match="at least one file"):
        ops.upload("h", [], None, wait=False)
    upload = ops.upload_set("h", "smoke", ("set.jsonl", b"{}"), None)
    assert (upload.path, upload.data, upload.uploads[0][0]) == (
        "/collections/h/eval-sets",
        {"name": "smoke"},
        "file",
    )


def test_query_bodies_for_streaming() -> None:
    assert ops.query_body("q", "h", {"top_k": None, "rerank": False}, stream=True) == {
        "question": "q",
        "collection": "h",
        "rerank": False,
        "stream": True,
    }


def test_finish_parses_or_raises() -> None:
    error = httpx.Response(404, json={"error": {"code": "not_found", "message": "gone"}})
    with pytest.raises(ApiError) as caught:
        ops.finish(ops.get_run("h", "r1"), error, "req")
    assert caught.value.code == "not_found" and caught.value.request_id == "req"
    down = httpx.Response(503, json={"status": "unavailable", "checks": {"vector_store": False}})
    assert ops.finish(ops.ready(), down, "req").status == "unavailable"
    assert ops.finish(ops.delete_collection("h"), httpx.Response(204), "req") is None
    chunks = httpx.Response(200, json={"items": []})
    assert ops.finish(ops.list_chunks("h", "d1"), chunks, "req") == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_operations.py -q`
Expected: FAIL with `ImportError` for `rag_engine.client._operations`.

- [ ] **Step 3: Write the operations**

Create `src/rag_engine/client/_operations.py`:

```python
"""Every endpoint described once: the request it sends and how its response is read.

The sync and async clients execute these descriptions; neither builds requests itself.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from rag_engine.client._transport import error_from_response
from rag_engine.client._uploads import FileInput
from rag_engine.client.models import (
    DeletedDocument,
    Health,
    IngestionJob,
    ModelInfo,
    Page,
    Readiness,
    ResultPage,
)
from rag_engine.core.models import (
    Answer,
    CollectionInfo,
    Document,
    DocumentChunk,
    RetrievalResult,
)
from rag_engine.evaluation.models import (
    EvalComparison,
    EvalRun,
    EvalSet,
    EvalSetCreated,
    EvalSetSummary,
)

JOB_FINAL = frozenset({"completed", "failed"})
RUN_FINAL = frozenset({"completed", "failed", "cancelled", "interrupted"})
LIST_LIMIT = 500
RESULTS_LIMIT = 200


@dataclass(frozen=True)
class Operation[T]:
    method: str
    path: str  # below /api/v1
    parse: Callable[[httpx.Response], T]
    params: Mapping[str, Any] | None = None
    json: Any = None
    data: Mapping[str, Any] | None = None
    uploads: tuple[tuple[str, FileInput], ...] = ()
    ok_statuses: frozenset[int] = frozenset()
    retry: bool = False  # only idempotent reads are retried


def finish[T](op: Operation[T], response: httpx.Response, request_id: str) -> T:
    if response.is_error and response.status_code not in op.ok_statuses:
        raise error_from_response(response, request_id)
    return op.parse(response)


def model[M: BaseModel](cls: type[M]) -> Callable[[httpx.Response], M]:
    """Parse the body into ``cls``, ignoring fields a newer server may have added."""

    def parse(response: httpx.Response) -> M:
        return cls.model_validate(response.json(), extra="ignore")

    return parse


def nothing(response: httpx.Response) -> None:
    return None


def raw_json(response: httpx.Response) -> dict[str, Any]:
    value: dict[str, Any] = response.json()
    return value


def chunk_items(response: httpx.Response) -> list[DocumentChunk]:
    return [DocumentChunk.model_validate(item, extra="ignore") for item in response.json()["items"]]


def compact(**options: Any) -> dict[str, Any]:
    """Drop options left as None, so the server's configuration applies."""
    return {key: value for key, value in options.items() if value is not None}


def _seg(value: str) -> str:
    return quote(value, safe="")


def _get[T](
    path: str, parse: Callable[[httpx.Response], T], params: Mapping[str, Any] | None = None
) -> Operation[T]:
    return Operation("GET", path, parse, params=params, retry=True)


def _in(collection: str, rest: str) -> str:
    return f"/collections/{_seg(collection)}{rest}"


# -- health and models ------------------------------------------------------


def health() -> Operation[Health]:
    return _get("/health", model(Health))


def ready() -> Operation[Readiness]:
    # Unavailable stores answer 503 with the same body: a result, not an error, never retried.
    return Operation("GET", "/health/ready", model(Readiness), ok_statuses=frozenset({503}))


def models() -> Operation[ModelInfo]:
    return _get("/models", model(ModelInfo))


def metrics() -> Operation[dict[str, Any]]:
    return _get("/metrics", raw_json)


# -- collections and documents ---------------------------------------------


def list_collections(limit: int, offset: int) -> Operation[Page[CollectionInfo]]:
    return _get("/collections", model(Page[CollectionInfo]), {"limit": limit, "offset": offset})


def get_collection(name: str) -> Operation[CollectionInfo]:
    return _get(f"/collections/{_seg(name)}", model(CollectionInfo))


def create_collection(name: str) -> Operation[CollectionInfo]:
    return Operation("POST", "/collections", model(CollectionInfo), json={"name": name})


def delete_collection(name: str) -> Operation[None]:
    return Operation("DELETE", f"/collections/{_seg(name)}", nothing)


def list_documents(collection: str, limit: int, offset: int) -> Operation[Page[Document]]:
    return _get(
        _in(collection, "/documents"), model(Page[Document]), {"limit": limit, "offset": offset}
    )


def get_document(collection: str, document_id: str) -> Operation[Document]:
    return _get(_in(collection, f"/documents/{_seg(document_id)}"), model(Document))


def list_chunks(collection: str, document_id: str) -> Operation[list[DocumentChunk]]:
    return _get(_in(collection, f"/documents/{_seg(document_id)}/chunks"), chunk_items)


def delete_document(collection: str, document_id: str) -> Operation[DeletedDocument]:
    return Operation(
        "DELETE", _in(collection, f"/documents/{_seg(document_id)}"), model(DeletedDocument)
    )


# -- ingestion ---------------------------------------------------------------


def upload(
    collection: str,
    files: Sequence[FileInput],
    metadata: Mapping[str, Any] | None,
    *,
    wait: bool,
) -> Operation[IngestionJob]:
    if not files:
        raise ValueError("give at least one file to upload")
    data: dict[str, Any] = {"collection": collection}
    if metadata is not None:
        data["metadata"] = json.dumps(dict(metadata))
    return Operation(
        "POST",
        "/ingestion",
        model(IngestionJob),
        params={"wait": "true"} if wait else None,
        data=data,
        uploads=tuple(("files", file) for file in files),
    )


def ingestion_job(job_id: str) -> Operation[IngestionJob]:
    return _get(f"/ingestion/{_seg(job_id)}", model(IngestionJob))


# -- retrieval and query ------------------------------------------------------


def retrieve(query: str, collection: str, options: Mapping[str, Any]) -> Operation[RetrievalResult]:
    body = compact(query=query, collection=collection, **options)
    return Operation("POST", "/retrieval", model(RetrievalResult), json=body)


def query_body(
    question: str, collection: str, options: Mapping[str, Any], *, stream: bool
) -> dict[str, Any]:
    return {**compact(question=question, collection=collection, **options), "stream": stream}


def query(question: str, collection: str, options: Mapping[str, Any]) -> Operation[Answer]:
    body = query_body(question, collection, options, stream=False)
    return Operation("POST", "/query", model(Answer), json=body)


# -- evaluation --------------------------------------------------------------


def upload_set(
    collection: str, name: str, file: FileInput, description: str | None
) -> Operation[EvalSetCreated]:
    return Operation(
        "POST",
        _in(collection, "/eval-sets"),
        model(EvalSetCreated),
        data=compact(name=name, description=description),
        uploads=(("file", file),),
    )


def list_sets(collection: str, limit: int, offset: int) -> Operation[Page[EvalSetSummary]]:
    return _get(
        _in(collection, "/eval-sets"),
        model(Page[EvalSetSummary]),
        {"limit": limit, "offset": offset},
    )


def get_set(collection: str, set_id: str) -> Operation[EvalSet]:
    return _get(_in(collection, f"/eval-sets/{_seg(set_id)}"), model(EvalSet))


def delete_set(collection: str, set_id: str) -> Operation[None]:
    return Operation("DELETE", _in(collection, f"/eval-sets/{_seg(set_id)}"), nothing)


def start_run(collection: str, set_id: str, params: Mapping[str, Any]) -> Operation[EvalRun]:
    return Operation(
        "POST",
        _in(collection, f"/eval-sets/{_seg(set_id)}/runs"),
        model(EvalRun),
        json=dict(params),
    )


def list_runs(collection: str, set_id: str, limit: int, offset: int) -> Operation[Page[EvalRun]]:
    return _get(
        _in(collection, f"/eval-sets/{_seg(set_id)}/runs"),
        model(Page[EvalRun]),
        {"limit": limit, "offset": offset},
    )


def get_run(collection: str, run_id: str) -> Operation[EvalRun]:
    return _get(_in(collection, f"/eval-runs/{_seg(run_id)}"), model(EvalRun))


def cancel_run(collection: str, run_id: str) -> Operation[EvalRun]:
    return Operation("POST", _in(collection, f"/eval-runs/{_seg(run_id)}/cancel"), model(EvalRun))


def delete_run(collection: str, run_id: str) -> Operation[None]:
    return Operation("DELETE", _in(collection, f"/eval-runs/{_seg(run_id)}"), nothing)


def results(
    collection: str, run_id: str, sort: str, errors_only: bool, limit: int, offset: int
) -> Operation[ResultPage]:
    params: dict[str, Any] = {"limit": limit, "offset": offset, "sort": sort}
    if errors_only:
        params["filter"] = "errors"
    return _get(_in(collection, f"/eval-runs/{_seg(run_id)}/results"), model(ResultPage), params)


def compare(
    collection: str, base: str, candidate: str, metric: str | None
) -> Operation[EvalComparison]:
    params = compact(base=base, candidate=candidate, metric=metric)
    return _get(_in(collection, "/eval-runs/compare"), model(EvalComparison), params)
```

Run `uv run ruff format src/rag_engine/client/_operations.py` after writing it; a few signatures above exceed 100 characters and the formatter wraps them.

- [ ] **Step 4: Run the checks**

Run: `uv run pytest tests/unit/test_sdk_operations.py -q`, then the full set.
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/rag_engine/client/_operations.py tests/unit/test_sdk_operations.py
git commit -m "Describe every API endpoint once for the client"
```

---

### Task 6: The sync client

**Files:**
- Create: `src/rag_engine/client/_sync.py`, `tests/unit/test_sdk_client.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_client.py`:

```python
"""Client over httpx.MockTransport: headers, retries, errors, paging, waiting, streaming."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from helpers import FakeGenerator, make_engine
from rag_engine.client._sync import Client
from rag_engine.client.errors import ApiError, StreamError, TransportError, WaitTimeoutError
from rag_engine.engine import IngestionSource

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
}


def job(status: str) -> dict[str, Any]:
    return {
        "id": "j1",
        "collection": "h",
        "status": status,
        "total": 1,
        "processed": 1 if status == "completed" else 0,
        "items": [],
        "created_at": "t",
        "updated_at": "t",
    }


def page(items: list[Any], next_offset: int | None = None, offset: int = 0) -> dict[str, Any]:
    return {"items": items, "limit": 500, "offset": offset, "next_offset": next_offset}


Handler = Callable[[httpx.Request], httpx.Response]


def make(handler: Handler, **options: Any) -> tuple[Client, list[httpx.Request], list[float]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()  # keep the body: files opened from paths close after the request
        requests.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record), base_url="http://rag.test")
    client = Client(http_client=http, **options)
    sleeps: list[float] = []
    client._sleep = sleeps.append
    return client, requests, sleeps


def test_requests_carry_auth_and_a_request_id() -> None:
    client, requests, _ = make(
        lambda r: httpx.Response(200, json=page([COLLECTION])), api_key="secret"
    )
    result = client.collections.list()
    assert result.items[0].name == "h"
    sent = requests[0]
    assert sent.url.path == "/api/v1/collections" and sent.url.params["limit"] == "100"
    assert sent.headers["Authorization"] == "Bearer secret"
    assert len(sent.headers["X-Request-ID"]) == 32


def test_errors_carry_the_envelope() -> None:
    client, _, _ = make(
        lambda r: httpx.Response(
            404,
            json={"error": {"code": "collection_not_found", "message": "no", "request_id": "r9"}},
        )
    )
    with pytest.raises(ApiError) as caught:
        client.collections.get("x")
    assert (caught.value.status, caught.value.code, caught.value.request_id) == (
        404,
        "collection_not_found",
        "r9",
    )


def test_reads_are_retried_and_writes_are_not() -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, json=COLLECTION)])
    client, requests, sleeps = make(lambda r: next(answers))
    assert client.collections.get("h").name == "h"
    assert len(requests) == 2 and sleeps == [0.5]

    client, requests, sleeps = make(lambda r: httpx.Response(503))
    with pytest.raises(ApiError):
        client.collections.create("h")
    assert len(requests) == 1 and sleeps == []

    limited = iter([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json=COLLECTION)])
    client, _, sleeps = make(lambda r: next(limited))
    client.collections.get("h")
    assert sleeps == [2.0]


def test_unreachable_server_raises_transport_error_after_retries() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client, requests, sleeps = make(refuse)
    with pytest.raises(TransportError) as caught:
        client.health()
    assert len(requests) == 3 and sleeps == [0.5, 1.0]
    assert caught.value.request_id is not None
    assert isinstance(caught.value.__cause__, httpx.ConnectError)


def test_readiness_503_is_a_result() -> None:
    client, requests, _ = make(
        lambda r: httpx.Response(503, json={"status": "unavailable", "checks": {"vector_store": False}})
    )
    assert client.ready().status == "unavailable" and len(requests) == 1


def test_iter_follows_next_offset() -> None:
    def pages(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        if offset == 0:
            return httpx.Response(200, json=page([COLLECTION, COLLECTION], next_offset=2))
        return httpx.Response(200, json=page([COLLECTION], offset=2))

    client, requests, _ = make(pages)
    assert len(list(client.collections.iter())) == 3
    assert [r.url.params["limit"] for r in requests] == ["500", "500"]


def test_upload_sends_files_and_closes_what_it_opened(tmp_path: Path) -> None:
    path = tmp_path / "errors.md"
    path.write_text("# Errors\n")
    client, requests, _ = make(lambda r: httpx.Response(202, json=job("queued")))
    result = client.ingestion.upload("h", [path, ("b.md", b"# B")], metadata={"team": "net"})
    assert result.status == "queued"
    body = requests[0].content.decode()
    assert 'name="collection"' in body and 'filename="errors.md"' in body
    assert 'filename="b.md"' in body and '{"team": "net"}' in body


def test_wait_polls_until_the_job_ends_or_time_runs_out() -> None:
    states = iter([job("running"), job("running"), job("completed")])
    client, _, sleeps = make(lambda r: httpx.Response(200, json=next(states)))
    assert client.ingestion.wait("j1", interval=0.25).status == "completed"
    assert sleeps == [0.25, 0.25]

    client, _, _ = make(lambda r: httpx.Response(200, json=job("running")))
    now = iter([0.0, 0.0, 5.0, 11.0])
    client._clock = lambda: next(now)
    with pytest.raises(WaitTimeoutError) as caught:
        client.ingestion.wait("j1", timeout=10)
    assert caught.value.last.status == "running"


def test_waiting_for_a_run_by_id_needs_its_collection() -> None:
    client, _, _ = make(lambda r: httpx.Response(500))
    with pytest.raises(ValueError, match="collection="):
        client.evaluation.wait("r1")


@pytest.fixture(scope="module")
def sse_body(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A real stream from the offline engine, encoded as the API encodes it."""
    rag = make_engine(tmp_path_factory.mktemp("sse"), generator=FakeGenerator("Reset [1]."))
    rag.create_collection("docs")
    text = b"# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"
    rag.ingest_sources("docs", [IngestionSource(data=text, filename="errors.md")])
    events = list(rag.stream_query("What does ECONNRESET mean?", "docs"))
    rag.close()
    parts = []
    for event in events:
        data = event.data if isinstance(event.data, str) else event.data.model_dump(mode="json")
        parts.append(f"event: {event.type}\ndata: {json.dumps(data)}\n\n")
    return "".join(parts)


class Chunks(httpx.SyncByteStream):
    def __init__(self, body: str, size: int = 7) -> None:
        self.parts = [body[i : i + size].encode() for i in range(0, len(body), size)]
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        yield from self.parts

    def close(self) -> None:
        self.closed = True


def test_stream_yields_events_and_the_answer(sse_body: str) -> None:
    stream_body = Chunks(sse_body)
    client, requests, _ = make(
        lambda r: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream_body)
    )
    with client.query_stream("What does ECONNRESET mean?", "docs", top_k=3) as stream:
        kinds = [event.type for event in stream]
    assert kinds[:2] == ["retrieval", "context"] and kinds[-1] == "answer"
    assert stream.answer is not None and stream.answer.text == "Reset [1]."
    assert json.loads(requests[0].content)["stream"] is True
    assert stream_body.closed


def test_leaving_a_stream_early_closes_it(sse_body: str) -> None:
    stream_body = Chunks(sse_body)
    client, _, _ = make(lambda r: httpx.Response(200, stream=stream_body))
    with client.query_stream("q", "docs") as stream:
        for event in stream:
            if event.type == "retrieval":
                break
    assert stream_body.closed and stream.answer is None


def test_stream_errors(sse_body: str) -> None:
    cut = sse_body[: sse_body.index("event: answer")]
    failing = cut + 'event: error\ndata: {"code": "generation_error", "message": "boom"}\n\n'
    client, _, _ = make(lambda r: httpx.Response(200, stream=Chunks(failing)))
    with pytest.raises(StreamError) as caught, client.query_stream("q", "docs") as stream:
        list(stream)
    assert caught.value.code == "generation_error" and caught.value.text == "Reset [1]."

    client, _, _ = make(lambda r: httpx.Response(200, stream=Chunks(cut)))
    with pytest.raises(StreamError, match="before the final answer"), client.query_stream("q", "docs") as stream:
        list(stream)

    client, _, _ = make(
        lambda r: httpx.Response(503, json={"error": {"code": "configuration_error", "message": "no model"}})
    )
    with pytest.raises(ApiError) as refused, client.query_stream("q", "docs"):
        pass
    assert refused.value.code == "configuration_error"


def test_owned_connections_close_and_injected_ones_stay_open() -> None:
    owned = Client("http://rag.test")
    with owned:
        pass
    assert owned._http.is_closed
    http = httpx.Client(base_url="http://rag.test")
    with Client(http_client=http):
        pass
    assert not http.is_closed
    http.close()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_client.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'rag_engine.client._sync'`.

- [ ] **Step 3: Write the sync client**

Create `src/rag_engine/client/_sync.py`:

```python
"""The synchronous client."""

from __future__ import annotations

import builtins
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from types import TracebackType
from typing import Any, Self, TypeVar

import httpx

from rag_engine.client import _operations as ops
from rag_engine.client._sse import SseParser
from rag_engine.client._stream import StreamState
from rag_engine.client._transport import (
    API_PREFIX,
    DEFAULT_BASE_URL,
    backoff,
    default_headers,
    error_from_response,
    new_request_id,
    response_request_id,
    retry_delay,
    should_retry_status,
)
from rag_engine.client._uploads import FileInput, multipart
from rag_engine.client.errors import TransportError, WaitTimeoutError
from rag_engine.client.models import (
    DeletedDocument,
    Health,
    IngestionJob,
    ModelInfo,
    Page,
    Readiness,
    ResultPage,
)
from rag_engine.core.models import (
    Answer,
    CollectionInfo,
    Document,
    DocumentChunk,
    MetadataFilter,
    QueryEvent,
    RetrievalMode,
    RetrievalResult,
)
from rag_engine.evaluation.models import (
    EvalComparison,
    EvalResult,
    EvalRun,
    EvalSet,
    EvalSetCreated,
    EvalSetSummary,
)

T = TypeVar("T")


class Client:
    """A client for a rag-engine server.

    ``api_key`` defaults to the RAG_ENGINE_API_KEY environment variable. With ``http_client``,
    that client is used as is (its base URL, timeout and transport apply; ``base_url`` and
    ``timeout`` are ignored) and it is not closed by :meth:`close`.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        api_key: str | None = None,
        timeout: float = 30.0,
        stream_timeout: float | None = None,
        max_retries: int = 2,
        headers: Mapping[str, str] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._headers = default_headers(api_key, headers)
        self._owns_http = http_client is None
        self._http = (
            http_client
            if http_client is not None
            else httpx.Client(base_url=base_url, timeout=timeout)
        )
        self._timeout = timeout
        self._stream_timeout = stream_timeout
        self._max_retries = max_retries
        self._sleep: Callable[[float], None] = time.sleep
        self._clock: Callable[[], float] = time.monotonic
        self.collections = Collections(self)
        self.documents = Documents(self)
        self.ingestion = Ingestion(self)
        self.evaluation = Evaluation(self)

    # -- lifecycle ------------------------------------------------------------

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # -- execution ------------------------------------------------------------

    def _run(self, op: ops.Operation[T]) -> T:
        attempt = 0
        while True:
            request_id = new_request_id()
            try:
                with multipart(op.uploads) as files:
                    response = self._http.request(
                        op.method,
                        API_PREFIX + op.path,
                        params=op.params,
                        json=op.json,
                        data=op.data,
                        files=files or None,
                        headers={**self._headers, "X-Request-ID": request_id},
                    )
            except httpx.TransportError as exc:
                if op.retry and attempt < self._max_retries:
                    self._sleep(backoff(attempt))
                    attempt += 1
                    continue
                raise TransportError(
                    f"could not reach the server: {exc}", request_id=request_id
                ) from exc
            if (
                op.retry
                and attempt < self._max_retries
                and should_retry_status(response.status_code)
            ):
                self._sleep(retry_delay(attempt, response))
                attempt += 1
                continue
            return ops.finish(op, response, request_id)

    def _pages(self, fetch: Callable[[int], Page[T]]) -> Iterator[T]:
        offset: int | None = 0
        while offset is not None:
            current = fetch(offset)
            yield from current.items
            offset = current.next_offset

    def _wait(
        self,
        poll: Callable[[], T],
        done: Callable[[T], bool],
        describe: Callable[[T], str],
        timeout: float | None,
        interval: float,
    ) -> T:
        deadline = None if timeout is None else self._clock() + timeout
        while True:
            current = poll()
            if done(current):
                return current
            if deadline is not None and self._clock() >= deadline:
                raise WaitTimeoutError(f"{describe(current)} after {timeout} s", current)
            self._sleep(interval)

    # -- top-level endpoints ----------------------------------------------------

    def health(self) -> Health:
        return self._run(ops.health())

    def ready(self) -> Readiness:
        return self._run(ops.ready())

    def models(self) -> ModelInfo:
        return self._run(ops.models())

    def metrics(self) -> dict[str, Any]:
        return self._run(ops.metrics())

    def retrieve(
        self,
        query: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        candidate_k: int | None = None,
    ) -> RetrievalResult:
        options = {
            "top_k": top_k,
            "mode": mode,
            "filters": filters,
            "rerank": rerank,
            "candidate_k": candidate_k,
        }
        return self._run(ops.retrieve(query, collection, options))

    def query(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Answer:
        options = _query_options(
            top_k, mode, filters, rerank, budget_tokens, temperature, max_tokens
        )
        return self._run(ops.query(question, collection, options))

    def query_stream(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> QueryStream:
        options = _query_options(
            top_k, mode, filters, rerank, budget_tokens, temperature, max_tokens
        )
        return QueryStream(self, ops.query_body(question, collection, options, stream=True))


def _query_options(
    top_k: int | None,
    mode: RetrievalMode | str | None,
    filters: MetadataFilter | None,
    rerank: bool | None,
    budget_tokens: int | None,
    temperature: float | None,
    max_tokens: int | None,
) -> dict[str, Any]:
    return {
        "top_k": top_k,
        "mode": mode,
        "filters": filters,
        "rerank": rerank,
        "budget_tokens": budget_tokens,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }


class QueryStream:
    """The events of one streamed query.

    Use it as a context manager and iterate over it; leaving the block closes the connection,
    so the server stops generating. ``answer`` is set once the final event has arrived. A
    stream can be read once.
    """

    def __init__(self, client: Client, body: dict[str, Any]) -> None:
        self._client = client
        self._body = body
        self._response: httpx.Response | None = None
        self._state: StreamState | None = None
        self._read = False
        self.answer: Answer | None = None

    def __enter__(self) -> Self:
        self._open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _open(self) -> tuple[httpx.Response, StreamState]:
        if self._response is not None and self._state is not None:
            return self._response, self._state
        client = self._client
        request_id = new_request_id()
        request = client._http.build_request(
            "POST",
            API_PREFIX + "/query",
            json=self._body,
            headers={
                **client._headers,
                "X-Request-ID": request_id,
                "Accept": "text/event-stream",
            },
            timeout=httpx.Timeout(client._timeout, read=client._stream_timeout),
        )
        try:
            response = client._http.send(request, stream=True)
        except httpx.TransportError as exc:
            raise TransportError(
                f"could not reach the server: {exc}", request_id=request_id
            ) from exc
        if response.is_error:
            try:
                response.read()
            finally:
                response.close()
            raise error_from_response(response, request_id)
        self._response = response
        self._state = StreamState(response_request_id(response, request_id))
        return response, self._state

    def __iter__(self) -> Iterator[QueryEvent]:
        if self._read:
            raise RuntimeError("a query stream can be read only once")
        self._read = True
        response, state = self._open()
        parser = SseParser()
        try:
            for text in response.iter_text():
                for server_event in parser.feed(text):
                    event = state.handle(server_event)
                    if event is None:
                        continue
                    if event.type == "answer":
                        self.answer = event.data
                    yield event
            self.answer = state.finish()
        except httpx.TransportError as exc:
            raise state.error("stream_interrupted", f"the stream was interrupted: {exc}") from exc
        finally:
            self.close()

    def close(self) -> None:
        if self._response is not None:
            self._response.close()


class _Namespace:
    def __init__(self, client: Client) -> None:
        self._client = client


class Collections(_Namespace):
    def list(self, limit: int = 100, offset: int = 0) -> Page[CollectionInfo]:
        return self._client._run(ops.list_collections(limit, offset))

    def iter(self) -> Iterator[CollectionInfo]:
        return self._client._pages(lambda offset: self.list(ops.LIST_LIMIT, offset))

    def get(self, name: str) -> CollectionInfo:
        return self._client._run(ops.get_collection(name))

    def create(self, name: str) -> CollectionInfo:
        return self._client._run(ops.create_collection(name))

    def delete(self, name: str) -> None:
        self._client._run(ops.delete_collection(name))


class Documents(_Namespace):
    def list(self, collection: str, limit: int = 100, offset: int = 0) -> Page[Document]:
        return self._client._run(ops.list_documents(collection, limit, offset))

    def iter(self, collection: str) -> Iterator[Document]:
        return self._client._pages(lambda offset: self.list(collection, ops.LIST_LIMIT, offset))

    def get(self, collection: str, document_id: str) -> Document:
        return self._client._run(ops.get_document(collection, document_id))

    def chunks(self, collection: str, document_id: str) -> builtins.list[DocumentChunk]:
        return self._client._run(ops.list_chunks(collection, document_id))

    def delete(self, collection: str, document_id: str) -> DeletedDocument:
        return self._client._run(ops.delete_document(collection, document_id))


class Ingestion(_Namespace):
    def upload(
        self,
        collection: str,
        files: Sequence[FileInput],
        *,
        metadata: Mapping[str, Any] | None = None,
        wait: bool = False,
    ) -> IngestionJob:
        """Upload files; with ``wait`` the server ingests them before answering."""
        return self._client._run(ops.upload(collection, files, metadata, wait=wait))

    def get(self, job_id: str) -> IngestionJob:
        return self._client._run(ops.ingestion_job(job_id))

    def wait(
        self, job: IngestionJob | str, *, timeout: float | None = 300.0, interval: float = 1.0
    ) -> IngestionJob:
        """Poll until the job is completed or failed; WaitTimeoutError after ``timeout``."""
        job_id = job if isinstance(job, str) else job.id
        return self._client._wait(
            lambda: self.get(job_id),
            lambda current: current.status in ops.JOB_FINAL,
            lambda current: f"ingestion job {job_id} is still {current.status}",
            timeout,
            interval,
        )


class Evaluation(_Namespace):
    def upload_set(
        self, collection: str, name: str, file: FileInput, *, description: str | None = None
    ) -> EvalSetCreated:
        return self._client._run(ops.upload_set(collection, name, file, description))

    def list_sets(self, collection: str, limit: int = 100, offset: int = 0) -> Page[EvalSetSummary]:
        return self._client._run(ops.list_sets(collection, limit, offset))

    def iter_sets(self, collection: str) -> Iterator[EvalSetSummary]:
        return self._client._pages(
            lambda offset: self.list_sets(collection, ops.LIST_LIMIT, offset)
        )

    def get_set(self, collection: str, set_id: str) -> EvalSet:
        return self._client._run(ops.get_set(collection, set_id))

    def delete_set(self, collection: str, set_id: str) -> None:
        self._client._run(ops.delete_set(collection, set_id))

    def start_run(
        self,
        collection: str,
        set_id: str,
        *,
        mode: RetrievalMode | str | None = None,
        rerank: bool | None = None,
        candidate_k: int | None = None,
        filters: MetadataFilter | None = None,
        k_values: Sequence[int] | None = None,
        answers: bool = False,
        top_k: int | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> EvalRun:
        params = ops.compact(
            mode=mode,
            rerank=rerank,
            candidate_k=candidate_k,
            filters=filters,
            k_values=builtins.list(k_values) if k_values is not None else None,
            answers=answers,
            top_k=top_k,
            budget_tokens=budget_tokens,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return self._client._run(ops.start_run(collection, set_id, params))

    def list_runs(
        self, collection: str, set_id: str, limit: int = 100, offset: int = 0
    ) -> Page[EvalRun]:
        return self._client._run(ops.list_runs(collection, set_id, limit, offset))

    def get_run(self, collection: str, run_id: str) -> EvalRun:
        return self._client._run(ops.get_run(collection, run_id))

    def cancel_run(self, collection: str, run_id: str) -> EvalRun:
        return self._client._run(ops.cancel_run(collection, run_id))

    def delete_run(self, collection: str, run_id: str) -> None:
        self._client._run(ops.delete_run(collection, run_id))

    def wait(
        self,
        run: EvalRun | str,
        *,
        collection: str | None = None,
        timeout: float | None = None,
        interval: float = 1.0,
    ) -> EvalRun:
        """Poll until the run ends; stopping the wait does not cancel the run."""
        if isinstance(run, EvalRun):
            collection, run_id = run.collection, run.id
        elif collection is None:
            raise ValueError("pass collection= when waiting for a run by its ID")
        else:
            run_id = run
        where = collection
        return self._client._wait(
            lambda: self.get_run(where, run_id),
            lambda current: current.status in ops.RUN_FINAL,
            lambda current: f"evaluation run {run_id} is still {current.status}",
            timeout,
            interval,
        )

    def results(
        self,
        collection: str,
        run_id: str,
        *,
        sort: str = "position",
        errors_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> ResultPage:
        return self._client._run(ops.results(collection, run_id, sort, errors_only, limit, offset))

    def iter_results(
        self, collection: str, run_id: str, *, sort: str = "position", errors_only: bool = False
    ) -> Iterator[EvalResult]:
        def fetch(offset: int) -> ResultPage:
            return self.results(
                collection,
                run_id,
                sort=sort,
                errors_only=errors_only,
                limit=ops.RESULTS_LIMIT,
                offset=offset,
            )

        return self._client._pages(fetch)

    def compare(
        self, collection: str, base: str, candidate: str, *, metric: str | None = None
    ) -> EvalComparison:
        return self._client._run(ops.compare(collection, base, candidate, metric))
```

Notes for the implementer:

- `_pages` takes a function returning `Page[T]`; `ResultPage` is a `Page[EvalResult]`, so `iter_results` reuses it.
- In `Evaluation.wait`, `where` exists so the lambda captures a `str` that mypy knows is not None.
- Run `uv run ruff format src/rag_engine/client/_sync.py`; it wraps the few long lines.

- [ ] **Step 4: Run the checks**

Run: `uv run pytest tests/unit/test_sdk_client.py -q`, then the full set.
Expected: all pass. If `test_stream_errors` reports that the text before the error is not `"Reset [1]."`, check that `FakeGenerator` streams that text in 4-character deltas before the cut, which the fixture relies on.

- [ ] **Step 5: Commit**

```bash
git add src/rag_engine/client/_sync.py tests/unit/test_sdk_client.py
git commit -m "Add the synchronous client"
```

---
### Task 7: The async client

**Files:**
- Create: `src/rag_engine/client/_async.py`, `tests/unit/test_sdk_async.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_async.py`:

```python
"""AsyncClient: same surface as Client, same rules, over httpx.AsyncClient."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from rag_engine.client import _async as aio
from rag_engine.client import _sync as sync
from rag_engine.client.errors import ApiError, WaitTimeoutError

COLLECTION = {
    "name": "h",
    "embedding_provider": "hashing",
    "embedding_model": "m",
    "dimension": 3,
    "metric": "cosine",
    "created_at": "2026-12-02T10:00:00+00:00",
}
PAIRS = [
    (sync.Client, aio.AsyncClient),
    (sync.Collections, aio.Collections),
    (sync.Documents, aio.Documents),
    (sync.Ingestion, aio.Ingestion),
    (sync.Evaluation, aio.Evaluation),
]
RENAMED = {"close": "aclose"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _public(cls: type) -> dict[str, inspect.Signature]:
    return {
        name: inspect.signature(member)
        for name, member in vars(cls).items()
        if callable(member) and not name.startswith("_")
    }


def _shape(signature: inspect.Signature) -> list[tuple[str, Any, Any]]:
    return [(p.name, p.kind, p.default) for p in signature.parameters.values()]


@pytest.mark.parametrize(("sync_cls", "async_cls"), PAIRS)
def test_the_two_clients_have_the_same_surface(sync_cls: type, async_cls: type) -> None:
    sync_methods, async_methods = _public(sync_cls), _public(async_cls)
    assert {RENAMED.get(name, name) for name in sync_methods} == set(async_methods)
    for name, signature in sync_methods.items():
        assert _shape(signature) == _shape(async_methods[RENAMED.get(name, name)]), name


def make(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[aio.AsyncClient, list[httpx.Request], list[float]]:
    requests: list[httpx.Request] = []

    async def record(request: httpx.Request) -> httpx.Response:
        await request.aread()
        requests.append(request)
        return handler(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(record), base_url="http://rag.test")
    client = aio.AsyncClient(http_client=http)
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    client._sleep = sleep
    return client, requests, sleeps


@pytest.mark.anyio
async def test_requests_retries_and_errors() -> None:
    answers = iter([httpx.Response(502), httpx.Response(200, json=COLLECTION)])
    client, requests, sleeps = make(lambda r: next(answers))
    assert (await client.collections.get("h")).name == "h"
    assert len(requests) == 2 and sleeps == [0.5]
    assert len(requests[0].headers["X-Request-ID"]) == 32

    client, _, _ = make(
        lambda r: httpx.Response(409, json={"error": {"code": "evaluation_busy", "message": "busy"}})
    )
    with pytest.raises(ApiError) as caught:
        await client.evaluation.start_run("h", "s1", mode="dense")
    assert caught.value.code == "evaluation_busy"


@pytest.mark.anyio
async def test_iter_and_wait() -> None:
    def pages(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        next_offset = 1 if offset == 0 else None
        body = {"items": [COLLECTION], "limit": 500, "offset": offset, "next_offset": next_offset}
        return httpx.Response(200, json=body)

    client, _, _ = make(pages)
    assert [c.name async for c in client.collections.iter()] == ["h", "h"]

    running = {
        "id": "j1",
        "collection": "h",
        "status": "running",
        "total": 1,
        "processed": 0,
        "items": [],
        "created_at": "t",
        "updated_at": "t",
    }
    client, _, sleeps = make(lambda r: httpx.Response(200, json=running))
    now = iter([0.0, 1.0, 3.0])
    client._clock = lambda: next(now)
    with pytest.raises(WaitTimeoutError):
        await client.ingestion.wait("j1", timeout=2, interval=0.5)
    assert sleeps == [0.5]


class Chunks(httpx.AsyncByteStream):
    def __init__(self, body: str) -> None:
        self.parts = [body[i : i + 5].encode() for i in range(0, len(body), 5)]
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self.parts:
            yield part

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.anyio
async def test_stream_and_early_exit() -> None:
    body = 'event: delta\ndata: "Re"\n\nevent: delta\ndata: "set"\n\n'
    stream_body = Chunks(body)
    client, _, _ = make(lambda r: httpx.Response(200, stream=stream_body))
    async with client.query_stream("q", "docs") as stream:
        async for event in stream:
            assert event.type == "delta"
            break
    assert stream_body.closed and stream.answer is None


@pytest.mark.anyio
async def test_owned_connections_close() -> None:
    owned = aio.AsyncClient("http://rag.test")
    async with owned:
        pass
    assert owned._http.is_closed
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_async.py -q`
Expected: FAIL with `ImportError` for `rag_engine.client._async`.

- [ ] **Step 3: Write the async client**

Create `src/rag_engine/client/_async.py` by copying `_sync.py` and applying these changes, which the surface test enforces:

1. Module docstring: `"""The asynchronous client."""`. Add `import asyncio` and import `AsyncIterator`, `Awaitable` from `collections.abc`.
2. Rename classes: `Client` → `AsyncClient`, `QueryStream` → `AsyncQueryStream`. Keep the namespace class names (`Collections`, `Documents`, `Ingestion`, `Evaluation`); they live in a different module.
3. `AsyncClient.__init__`: `http_client: httpx.AsyncClient | None`, create `httpx.AsyncClient(base_url=base_url)`, `self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep`.
4. Lifecycle: `async def aclose(self)` (awaits `self._http.aclose()` when owned), `async def __aenter__`, `async def __aexit__`; no `close`, `__enter__` or `__exit__`.
5. `_run`, `_wait` and every endpoint method become `async def`; `self._http.request(...)` becomes `await self._http.request(...)`; `self._sleep(...)` becomes `await self._sleep(...)`; `poll` in `_wait` is a `Callable[[], Awaitable[T]]` and is awaited; namespace methods `return await self._client._run(...)`.
6. `_pages` becomes an async generator:

   ```python
   async def _pages(self, fetch: Callable[[int], Awaitable[Page[T]]]) -> AsyncIterator[T]:
       offset: int | None = 0
       while offset is not None:
           current = await fetch(offset)
           for item in current.items:
               yield item
           offset = current.next_offset
   ```

   The `iter`, `iter_sets` and `iter_results` methods stay plain `def`s returning `AsyncIterator[...]` (they return the async generator; callers use `async for`). In `iter_results`, `fetch` becomes `async def fetch(offset: int) -> ResultPage: return await self.results(...)`. The `lambda offset: self.list(...)` forms work unchanged, since `self.list(...)` returns an awaitable.
7. `query_stream` stays a plain `def` returning `AsyncQueryStream`, so it is used as `async with client.query_stream(...) as stream`.
8. `AsyncQueryStream`:

   ```python
   class AsyncQueryStream:
       """The events of one streamed query; use ``async with`` and ``async for``."""

       def __init__(self, client: AsyncClient, body: dict[str, Any]) -> None:
           self._client = client
           self._body = body
           self._response: httpx.Response | None = None
           self._state: StreamState | None = None
           self._read = False
           self.answer: Answer | None = None

       async def __aenter__(self) -> Self:
           await self._open()
           return self

       async def __aexit__(
           self,
           exc_type: type[BaseException] | None,
           exc: BaseException | None,
           traceback: TracebackType | None,
       ) -> None:
           await self.aclose()

       async def _open(self) -> tuple[httpx.Response, StreamState]:
           if self._response is not None and self._state is not None:
               return self._response, self._state
           client = self._client
           request_id = new_request_id()
           request = client._http.build_request(
               "POST",
               API_PREFIX + "/query",
               json=self._body,
               headers={
                   **client._headers,
                   "X-Request-ID": request_id,
                   "Accept": "text/event-stream",
               },
               timeout=httpx.Timeout(client._timeout, read=client._stream_timeout),
           )
           try:
               response = await client._http.send(request, stream=True)
           except httpx.TransportError as exc:
               raise TransportError(
                   f"could not reach the server: {exc}", request_id=request_id
               ) from exc
           if response.is_error:
               try:
                   await response.aread()
               finally:
                   await response.aclose()
               raise error_from_response(response, request_id)
           self._response = response
           self._state = StreamState(response_request_id(response, request_id))
           return response, self._state

       def __aiter__(self) -> AsyncIterator[QueryEvent]:
           return self._events()

       async def _events(self) -> AsyncIterator[QueryEvent]:
           if self._read:
               raise RuntimeError("a query stream can be read only once")
           self._read = True
           response, state = await self._open()
           parser = SseParser()
           try:
               async for text in response.aiter_text():
                   for server_event in parser.feed(text):
                       event = state.handle(server_event)
                       if event is None:
                           continue
                       if event.type == "answer":
                           self.answer = event.data
                       yield event
               self.answer = state.finish()
           except httpx.TransportError as exc:
               raise state.error("stream_interrupted", f"the stream was interrupted: {exc}") from exc
           finally:
               await self.aclose()

       async def aclose(self) -> None:
           if self._response is not None:
               await self._response.aclose()
   ```

9. `Ingestion.upload` accepts the same `FileInput` values. httpx reads synchronous file objects inside an async request; that is acceptable for the small documents this API takes.

- [ ] **Step 4: Run the checks**

Run: `uv run pytest tests/unit/test_sdk_async.py -q`, then the full set.
Expected: all pass. The surface test names any method whose parameters differ between the two clients.

- [ ] **Step 5: Commit**

```bash
git add src/rag_engine/client/_async.py tests/unit/test_sdk_async.py
git commit -m "Add the asynchronous client"
```

---

### Task 8: Integration tests against the real API

**Files:**
- Create: `tests/integration/test_sdk.py`

- [ ] **Step 1: Write the tests**

Create `tests/integration/test_sdk.py`:

```python
"""Both clients against the real FastAPI app in process, with the offline test engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.client._async import AsyncClient
from rag_engine.client._sync import Client
from rag_engine.client.errors import ApiError
from rag_engine.config import ApiSettings

DOCS = {
    "errors.md": b"# Errors\n\nECONNRESET means the peer reset the TCP connection.\n",
    "timeouts.md": b"# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n",
}
SET = "\n".join(
    json.dumps(item)
    for item in [
        {
            "id": "reset",
            "question": "What does ECONNRESET mean?",
            "relevant": ["errors.md"],
            "answers": ["the peer reset the connection"],
        },
        {
            "id": "timeout",
            "question": "What does ETIMEDOUT mean?",
            "relevant": {"timeouts.md": 1, "gone.md": 2},
        },
    ]
).encode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def app_for(tmp_path: Path, **api: Any) -> tuple[FastAPI, RAGEngine]:
    rag = make_engine(tmp_path, generator=FakeGenerator("Reset [1]."))
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    return create_app(settings, engine=rag), rag


def test_sync_client_end_to_end(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    path = tmp_path / "errors.md"
    path.write_bytes(DOCS["errors.md"])
    with TestClient(app) as http, Client(http_client=http) as client:
        assert client.health().status == "ok"
        assert client.ready().status == "ready"
        models = client.models()
        assert models.generation is not None and models.generation.model == "fake-model"

        client.collections.create("docs")
        job = client.ingestion.upload(
            "docs", [path, ("timeouts.md", DOCS["timeouts.md"])], metadata={"team": "net"}, wait=True
        )
        assert job.status == "completed"
        assert [item.status for item in job.items] == ["indexed", "indexed"]
        assert client.ingestion.wait(job).status == "completed"
        documents = list(client.documents.iter("docs"))
        assert {d.source_key for d in documents} == {"errors.md", "timeouts.md"}
        assert documents[0].metadata["team"] == "net"
        assert client.documents.chunks("docs", documents[0].id)

        result = client.retrieve("What does ECONNRESET mean?", "docs", top_k=2, mode="sparse")
        assert result.hits and result.trace.mode == "sparse"
        answer = client.query("What does ECONNRESET mean?", "docs")
        assert answer.text == "Reset [1]." and answer.citations
        with client.query_stream("What does ECONNRESET mean?", "docs") as stream:
            kinds = [event.type for event in stream]
        assert kinds[:2] == ["retrieval", "context"] and kinds[-1] == "answer"
        assert stream.answer is not None and stream.answer.text == "Reset [1]."

        created = client.evaluation.upload_set(
            "docs", "smoke", ("smoke.jsonl", SET), description="two questions"
        )
        assert created.item_count == 2
        assert [m.source_key for m in created.missing_documents] == ["gone.md"]
        first = client.evaluation.wait(
            client.evaluation.start_run("docs", created.id, mode="sparse")
        )
        second = client.evaluation.wait(
            client.evaluation.start_run("docs", created.id, mode="dense", answers=True)
        )
        assert first.status == second.status == "completed"
        assert second.aggregates is not None and second.aggregates.answers is not None
        assert second.aggregates.answers.scored_answers == 1

        page = client.evaluation.results("docs", second.id, sort="ndcg@10")
        assert page.total == 2 and all(item.error is None for item in page.items)
        assert len(list(client.evaluation.iter_results("docs", second.id))) == 2
        comparison = client.evaluation.compare("docs", first.id, second.id)
        assert {change.field for change in comparison.parameter_changes} >= {"mode", "answers"}
        assert [s.id for s in client.evaluation.iter_sets("docs")] == [created.id]
        assert client.evaluation.get_set("docs", created.id).items[0].id == "reset"
        assert client.evaluation.list_runs("docs", created.id).items[0].id == second.id

        client.evaluation.delete_run("docs", first.id)
        client.evaluation.delete_set("docs", created.id)
        deleted = client.documents.delete("docs", documents[0].id)
        assert deleted.chunks_removed >= 1
        client.collections.delete("docs")
        with pytest.raises(ApiError) as caught:
            client.collections.get("docs")
        assert (caught.value.status, caught.value.code) == (404, "collection_not_found")
        assert caught.value.request_id
    rag.close()


def test_keys_are_sent_and_refusals_are_api_errors(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    app, rag = app_for(tmp_path, api_keys=keys)
    with TestClient(app) as http:
        with pytest.raises(ApiError) as missing:
            Client(http_client=http, api_key="").collections.list()
        assert missing.value.status == 401
        Client(http_client=http, api_key="admin-key").collections.create("docs")
        with pytest.raises(ApiError) as forbidden:
            Client(http_client=http, api_key="reader-key").documents.list("docs")
        assert forbidden.value.status == 403
    rag.close()


@pytest.mark.anyio
async def test_async_client_end_to_end(tmp_path: Path) -> None:
    app, rag = app_for(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://rag.test") as http,
        AsyncClient(http_client=http) as client,
    ):
        await client.collections.create("docs")
        job = await client.ingestion.upload(
            "docs", [("errors.md", DOCS["errors.md"]), ("timeouts.md", DOCS["timeouts.md"])]
        )
        assert (await client.ingestion.wait(job, interval=0.05)).status == "completed"
        answer = await client.query("What does ECONNRESET mean?", "docs")
        assert answer.text == "Reset [1]."
        async with client.query_stream("What does ECONNRESET mean?", "docs") as stream:
            kinds = [event.type async for event in stream]
        assert kinds[-1] == "answer" and stream.answer is not None

        created = await client.evaluation.upload_set("docs", "smoke", ("smoke.jsonl", SET))
        run = await client.evaluation.wait(
            await client.evaluation.start_run("docs", created.id), interval=0.05
        )
        assert run.status == "completed"
        assert len([r async for r in client.evaluation.iter_results("docs", run.id)]) == 2
        assert [c.name async for c in client.collections.iter()] == ["docs"]
    rag.close()
```

`api_key=""` disables the environment fallback, so the first request in the key test is sent without a key even when `RAG_ENGINE_API_KEY` is set.

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/integration/test_sdk.py -q`
Expected: PASS. These tests use only code from earlier tasks; a failure here is a bug in the client or a mismatch with the API. If `scored_answers` is not 1, check that the set's first item carries `answers` (only questions with reference answers are scored).

- [ ] **Step 3: Run the full checks**

Run: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q`
Expected: all pass.

- [ ] **Step 4: Commit**

```bash
git add tests/integration/test_sdk.py
git commit -m "Test both clients against the real API"
```

---

### Task 9: Public exports, import weight and documentation

**Files:**
- Modify: `src/rag_engine/client/__init__.py`, `README.md`, `CHANGELOG.md`, `ROADMAP.md`, `docs/api/rest.md`, `docs/superpowers/specs/2026-12-02-python-sdk-design.md`
- Create: `tests/unit/test_sdk_imports.py`, `docs/guides/python-sdk.md`, `examples/sdk_quickstart.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_sdk_imports.py`:

```python
"""The client's public names, and that importing it does not load the engine."""

from __future__ import annotations

import subprocess
import sys

from rag_engine import client


def test_public_names() -> None:
    assert sorted(client.__all__) == client.__all__
    for name in ("Client", "AsyncClient", "ApiError", "StreamError", "QueryStream", "Page"):
        assert name in client.__all__ and hasattr(client, name)


def test_importing_the_client_does_not_load_the_engine() -> None:
    code = (
        "import sys, rag_engine.client;"
        "print('numpy' in sys.modules, 'rag_engine.engine' in sys.modules)"
    )
    result = subprocess.run(  # noqa: S603 - a fixed command with the test's own interpreter
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == ["False", "False"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_sdk_imports.py -q`
Expected: `test_public_names` FAILS (`module 'rag_engine.client' has no attribute '__all__'`). The import test should already pass; if it fails, find the import that pulls in the engine (`python -X importtime -c "import rag_engine.client"`) and remove it.

- [ ] **Step 3: Export the public names**

Replace `src/rag_engine/client/__init__.py` with:

```python
"""Python client for the rag-engine REST API.

    from rag_engine.client import Client

    with Client("http://127.0.0.1:8000") as rag:
        answer = rag.query("Is PUT idempotent?", collection="handbook")

See docs/guides/python-sdk.md.
"""

from rag_engine.client._async import AsyncClient, AsyncQueryStream
from rag_engine.client._sync import Client, QueryStream
from rag_engine.client.errors import (
    ApiError,
    ClientError,
    StreamError,
    TransportError,
    WaitTimeoutError,
)
from rag_engine.client.models import (
    DeletedDocument,
    EmbeddingModel,
    GenerationModel,
    Health,
    IngestionJob,
    ModelInfo,
    Page,
    Readiness,
    RerankerModel,
    ResultPage,
)

__all__ = [
    "ApiError",
    "AsyncClient",
    "AsyncQueryStream",
    "Client",
    "ClientError",
    "DeletedDocument",
    "EmbeddingModel",
    "GenerationModel",
    "Health",
    "IngestionJob",
    "ModelInfo",
    "Page",
    "QueryStream",
    "Readiness",
    "RerankerModel",
    "ResultPage",
    "StreamError",
    "TransportError",
    "WaitTimeoutError",
]
```

- [ ] **Step 4: Write the guide**

Create `docs/guides/python-sdk.md`:

````markdown
# Python client

`rag_engine.client` talks to a rag-engine server over its REST API. It ships with the
`rag-engine` package (`pip install rag-engine`) and returns the same models as the in-process
`RAGEngine`: `Answer`, `RetrievalResult`, `CollectionInfo`, `Document`, `QueryEvent`.

```python
from rag_engine.client import Client

with Client("http://127.0.0.1:8000", api_key="...") as rag:
    rag.collections.create("handbook")
    rag.ingestion.upload("handbook", ["docs/networking.md"], wait=True)
    answer = rag.query("What does ECONNRESET mean?", collection="handbook")
    print(answer.text)
    for citation in answer.citations:
        print(citation.marker, citation.document_title, citation.excerpt)
```

## Connecting

`Client(base_url, *, api_key=None, timeout=30.0, stream_timeout=None, max_retries=2,
headers=None, http_client=None)`

- `api_key` defaults to the `RAG_ENGINE_API_KEY` environment variable and is sent as
  `Authorization: Bearer`. Pass `api_key=""` to send no key even when the variable is set.
- `timeout` applies to each request; `stream_timeout` is the longest wait between two events of
  a streamed answer (no limit by default, since a slow model can pause).
- `http_client` takes an `httpx.Client` you configured (proxies, certificates, a test
  transport). Its own base URL and timeout apply, and the client does not close it.

Close the client with `close()` or use it as a context manager.

## Collections, documents and ingestion

```python
rag.collections.list()               # one page: items, limit, offset, next_offset
for info in rag.collections.iter():  # every collection, page after page
    print(info.name, info.document_count)

job = rag.ingestion.upload(
    "handbook",
    ["docs/errors.md", ("notes.md", b"# Notes"), open("table.csv", "rb")],
    metadata={"team": "platform"},
)
job = rag.ingestion.wait(job, timeout=300)   # polls until completed or failed
for item in job.items:
    print(item.source, item.status, item.error)

for document in rag.documents.iter("handbook"):
    chunks = rag.documents.chunks("handbook", document.id)
```

Files are given as paths, `(name, bytes)`, `(name, file)` or open binary files with a name.
Bare `bytes` are refused because the server picks the parser from the file name.
`upload(..., wait=True)` asks the server to ingest before answering. A job interrupted by a
server restart stays `running` on the server, so waiting for it ends with `WaitTimeoutError`.

## Retrieval and answers

```python
result = rag.retrieve("rotate API keys", "handbook", top_k=5, mode="hybrid")
for hit in result.hits:
    print(hit.rank, hit.score, hit.chunk.metadata.document_title)

answer = rag.query("How are API keys rotated?", "handbook", temperature=0.2)
```

Options left out use the server's configuration.

### Streaming

```python
with rag.query_stream("How are API keys rotated?", "handbook") as stream:
    for event in stream:            # retrieval, context, delta..., answer
        if event.type == "delta":
            print(event.data, end="", flush=True)
answer = stream.answer
```

Leaving the `with` block, also through `break`, closes the connection and stops generation. If
the server reports an error mid-stream, or the connection ends before the answer, `StreamError`
is raised with `retrieval`, `context` and the `text` received so far.

## Evaluation

```python
created = rag.evaluation.upload_set("handbook", "smoke", "questions.jsonl")
print(created.missing_documents)    # judged documents that are not in the collection

run = rag.evaluation.start_run("handbook", created.id, mode="dense", k_values=[1, 5, 10])
run = rag.evaluation.wait(run)      # completed, failed, cancelled or interrupted
print(run.aggregates.retrieval["ndcg@10"])

for result in rag.evaluation.iter_results("handbook", run.id, sort="ndcg@10"):
    print(result.item_id, result.error or result.metrics)

comparison = rag.evaluation.compare("handbook", base=older.id, candidate=run.id)
for question in comparison.questions.regressed:
    print(question.question, question.base, "→", question.candidate)
```

Stopping a `wait` does not stop the run on the server; call `cancel_run`. Only one run can be in
progress on a server; starting another raises `ApiError` with `code == "evaluation_busy"`.

## Errors

| Exception | When |
|---|---|
| `ApiError` | the server answered with an error: `status`, `code`, `message`, `request_id`, `details` |
| `TransportError` | the server could not be reached or did not answer in time |
| `StreamError` | a streamed answer failed after it started (an `ApiError` with status 200) |
| `WaitTimeoutError` | `wait` ran out of time; `last` holds the last state read |

All derive from `rag_engine.RagEngineError`. Compare `code` with the codes listed in
[the REST reference](../api/rest.md), for example `collection_not_found` or `evaluation_busy`.
`request_id` matches the server's logs.

Reads (`GET`) are retried up to `max_retries` times on connection errors, 429 (honouring
`Retry-After`) and 502, 503 and 504, after 0.5 s and then 1 s. Uploads, deletions, queries and
evaluation runs are never retried automatically.

## Async

`AsyncClient` has the same methods as coroutines:

```python
from rag_engine.client import AsyncClient

async with AsyncClient("http://127.0.0.1:8000") as rag:
    answer = await rag.query("Is PUT idempotent?", "handbook")
    async with rag.query_stream("Is PUT idempotent?", "handbook") as stream:
        async for event in stream:
            ...
    async for info in rag.collections.iter():
        ...
```

## Paging

`list`, `list_sets`, `list_runs` and `results` return one page; `iter`, `iter_sets` and
`iter_results` follow `next_offset` until the end. Offset paging can skip or repeat items when
the data changes while you iterate.

## Compatibility

The client ignores fields it does not know, so it keeps working with a newer server that adds
fields. `rag.health().version` reports the server's version.
````

- [ ] **Step 5: Write the example**

Create `examples/sdk_quickstart.py`:

```python
"""Index the sample documents on a running server, ask a question and stream an answer.

    rag-engine serve            # in another terminal
    python examples/sdk_quickstart.py
"""

from __future__ import annotations

from pathlib import Path

from rag_engine.client import ApiError, Client

SAMPLES = Path(__file__).parent / "sample-docs"


def main() -> None:
    with Client() as rag:
        try:
            rag.collections.create("quickstart")
        except ApiError as error:
            if error.code != "conflict":
                raise
        files = sorted(p for p in SAMPLES.iterdir() if p.is_file())
        job = rag.ingestion.upload("quickstart", files, wait=True)
        print(f"ingested {job.processed} of {job.total} files")

        result = rag.retrieve("What does ECONNRESET mean?", "quickstart", top_k=3)
        for hit in result.hits:
            print(f"{hit.rank}. {hit.chunk.metadata.document_title} ({hit.score:.3f})")

        if rag.models().generation is None:
            print("no generation model is configured; skipping the answer")
            return
        with rag.query_stream("What does ECONNRESET mean?", "quickstart") as stream:
            for event in stream:
                if event.type == "delta":
                    print(event.data, end="", flush=True)
        print()


if __name__ == "__main__":
    main()
```

Creating a collection that exists raises `ConflictError`, code `conflict` (`engine.py`), so a second run of the example reuses the collection.

- [ ] **Step 6: README, CHANGELOG, ROADMAP, REST reference and spec**

In `README.md`, after the paragraph that starts "`rag-engine serve` also serves a web console", add:

```markdown
From Python, `rag_engine.client` wraps the API with `Client` and `AsyncClient`: collections,
uploads, retrieval, streamed answers and live evaluation, with the same result types as the
in-process engine. See [docs/guides/python-sdk.md](docs/guides/python-sdk.md).
```

In `CHANGELOG.md`, under `## [Unreleased]` → `### Added`, add at the end:

```markdown
- Python client `rag_engine.client`: `Client` and `AsyncClient` for every API endpoint, with
  streamed answers as `QueryEvent`s, uploads from paths or bytes, waiting for ingestion jobs and
  evaluation runs, iteration over every page, typed errors with request IDs, and retries of
  reads on connection errors, 429 and 502–504. Results use the engine's own models.
```

and under `### Changed`:

```markdown
- Evaluation responses are described by typed models in the OpenAPI schema (runs, aggregates,
  per-question results, comparisons); the JSON is unchanged. `QueryEvent` moved to
  `rag_engine.core.models` (still importable from `rag_engine` and `rag_engine.engine`).
- The minimum pydantic version is 2.12.
```

In `ROADMAP.md`, replace the bullet list under `## v0.2.0 — Developer experience` with:

```markdown
- [x] Web interface (overview, collections, documents, upload and ingestion progress, query
  playground, retrieval inspector, citation viewer, model configuration, diagnostics)
- [x] Python SDK for the REST API (`rag_engine.client`)
- [ ] sentence-transformers provider (enables BGE-M3 and other PyTorch-only models)
- [ ] vLLM, llama.cpp and Gemini generation adapters
- [ ] Improved document management (bulk operations, metadata updates without re-ingestion)
- [ ] OpenTelemetry traces and metrics export (opt-in)
- [x] Evaluation endpoint and dashboard
```

In `docs/api/rest.md`, after the first paragraph, add:

```markdown
From Python, use the client in `rag_engine.client` ([guide](../guides/python-sdk.md)).
```

In `docs/superpowers/specs/2026-12-02-python-sdk-design.md`, change the status line to
`Date: 2026-12-02. Status: approved design; implemented (branch `python-sdk`).`

- [ ] **Step 7: Final verification**

```bash
uv run ruff check src tests scripts examples/sdk_quickstart.py && uv run ruff format --check src tests scripts examples/sdk_quickstart.py && uv run mypy
uv run pytest -q
npm --prefix web run lint && npm --prefix web run typecheck && npm --prefix web test
```

Expected: every command succeeds. The web checks guard the console against the evaluation API change (its responses must be byte-for-byte the same JSON).

- [ ] **Step 8: Commit**

```bash
git add src/rag_engine/client/__init__.py tests/unit/test_sdk_imports.py docs/guides/python-sdk.md examples/sdk_quickstart.py README.md CHANGELOG.md ROADMAP.md docs/api/rest.md docs/superpowers/specs/2026-12-02-python-sdk-design.md
git commit -m "Export the Python client and document it"
```

---

## After this plan

- A separate lightweight `rag-engine-client` wheel, if users ask for an install without numpy and the parsers. The import path `rag_engine.client` would not change.
- CLI commands that work against a server through the client (for example `rag-engine eval run --server URL`).
- The evaluator-owned worker thread for shutdown, and the remaining v0.2.0 items in the roadmap.
