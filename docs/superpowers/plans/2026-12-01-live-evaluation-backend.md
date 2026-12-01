# Live Evaluation Backend Implementation Plan (plan 1 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store evaluation sets on a collection, run them as background jobs against the live collection (retrieval always, answers on request), keep every run with per-question results and an environment snapshot, and compare two runs, all through the REST API.

**Architecture:** Pure pieces first: answer scoring moved out of the benchmark runner (`evaluation/answers.py`), set parsing (`evaluation/sets.py`), aggregation (`evaluation/aggregate.py`) and comparison (`evaluation/compare.py`). SQLite migration v3 stores sets, runs and results. `evaluation/live.py` holds `LiveEvaluator`, which runs one set item by item through `RAGEngine.retrieve`/`query`. `api/evaluation.py` registers the endpoints; `api/app.py` wires the evaluator and marks unfinished runs `interrupted` on startup.

**Tech Stack:** Python 3.12, FastAPI, Pydantic 2, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-live-evaluation-design.md`.

---

## Conventions for every task

- Work on the branch `evaluation-backend`, never on `main`.
- Commands use `uv run`. Without `uv` on PATH (as on the maintainer's Windows machine), use `.venv/Scripts/python -m pytest`, `.venv/Scripts/ruff` and `.venv/Scripts/mypy` instead.
- A task is done when `uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy && uv run pytest -q` all pass. Run `uv run ruff format src tests` before committing if the format check fails.
- LF line endings. Commits use the configured git identity, a short imperative subject, no co-author or tool trailers.
- Messages in errors follow the existing style: lowercase, say what is wrong and what to do.

## Facts this plan relies on

- `core/ids.py`: `document_id(collection, source_key)` is a UUID5 of the collection and source key, so judgments by `source_key` survive re-ingestion.
- `RAGEngine.retrieve(query, collection, *, top_k, mode, filters, rerank, candidate_k)` returns `RetrievalResult` (`hits[]` with `chunk.metadata.document_id`, `score`, `score_kind`; `trace.stages[]`, `trace.total_latency_ms`). `RetrievalRequest.top_k` is at most 200.
- `RAGEngine.query(question, collection, *, top_k, mode, filters, rerank, budget_tokens, options)` returns `Answer`; it raises `ConfigurationError` without a generator and abstains without calling the generator when nothing is retrieved.
- `SQLiteStore` serializes access with an `RLock`; `_transaction()` is `BEGIN IMMEDIATE` under that lock, and `PRAGMA foreign_keys = ON` is set. `delete_collection` deletes rows explicitly, then the collection row.
- `api/app.py` maps errors to statuses in `status_for`; `InvalidInputError` is 400, `DocumentRejectedError` 422, `ConflictError` 409, `ConfigurationError` 503.
- `tests/helpers.py`: `make_engine(tmp_path, generator=...)` builds an offline engine (hashing embedder, in-memory vectors); `FakeGenerator(respond)` takes a string or a callable on the messages and reports 10 prompt and 5 completion tokens.
- `tests/unit/test_lexical_index.py:383` pins `len(MIGRATIONS) == 2`; Task 4 changes it to 3.

## File structure

| File | Responsibility |
|---|---|
| `src/rag_engine/evaluation/answers.py` (create) | `answer_record`, `summarize_answers` |
| `src/rag_engine/evaluation/metrics.py` (modify) | add `latency_summary` (moved from the runner) |
| `src/rag_engine/evaluation/runner.py` (modify) | use `answers.py` and `latency_summary` |
| `src/rag_engine/core/errors.py` (modify) | `details` on errors, `EvalSetRejectedError`, `EvaluationBusyError`, `PayloadTooLargeError` (moved from the API) |
| `src/rag_engine/config.py` (modify) | `EvaluationSettings.max_set_items` |
| `src/rag_engine/evaluation/sets.py` (create) | `EvalItem`, JSONL/CSV parsing and validation, `relevant_keys` |
| `src/rag_engine/storage/sqlite.py` (modify) | migration v3, set/run/result methods |
| `src/rag_engine/evaluation/aggregate.py` (create) | `aggregate_results` |
| `src/rag_engine/evaluation/compare.py` (create) | `compare_runs`, `question_value`, `is_question_metric` |
| `src/rag_engine/evaluation/live.py` (create) | `RunParams`, `LiveEvaluator` |
| `src/rag_engine/api/schemas.py` (modify) | evaluation response models |
| `src/rag_engine/api/evaluation.py` (create) | the evaluation endpoints |
| `src/rag_engine/api/app.py` (modify) | details in error bodies, status mapping, evaluator wiring, startup recovery |
| `tests/unit/test_answers.py`, `tests/unit/test_eval_sets.py`, `tests/unit/test_eval_storage.py`, `tests/unit/test_eval_aggregate_compare.py` (create) | unit tests |
| `tests/integration/test_live_evaluation.py`, `tests/integration/test_evaluation_api.py` (create) | evaluator and API tests |
| `docs/api/rest.md`, `docs/guides/evaluation.md`, `docs/guides/configuration.md`, `README.md`, `CHANGELOG.md`, the spec (modify) | documentation |

---

### Task 1: Shared answer scoring

**Files:**
- Create: `src/rag_engine/evaluation/answers.py`, `tests/unit/test_answers.py`
- Modify: `src/rag_engine/evaluation/metrics.py`, `src/rag_engine/evaluation/runner.py`, `tests/unit/test_metrics.py`

The benchmark runner keeps answer statistics in a running dict. Live evaluation needs to recompute a summary from stored per-question records (after a restart, for instance), so scoring becomes two pure functions: one record per answer, and a summary computed from records. Records gain `answerable`, token and latency fields; aggregate numbers stay the same.

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_answers.py`:

```python
"""Answer scoring shared by the benchmark runner and live evaluation."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.answers import answer_record, summarize_answers

DOC = b"# Errors\n\nECONNRESET means the peer reset the TCP connection with an RST segment."


@pytest.fixture
def engines(tmp_path: Path) -> Iterator[list[RAGEngine]]:
    made: list[RAGEngine] = []
    yield made
    for rag in made:
        rag.close()


def engine(tmp_path: Path, made: list[RAGEngine], reply: str) -> RAGEngine:
    rag = make_engine(tmp_path / f"e{len(made)}", generator=FakeGenerator(reply))
    made.append(rag)
    rag.create_collection("docs")
    rag.create_collection("empty")
    rag.ingest_sources(
        "docs", [IngestionSource(data=DOC, filename="errors.md", source_key="errors.md")]
    )
    return rag


def test_record_of_an_answered_question(tmp_path: Path, engines: list[RAGEngine]) -> None:
    rag = engine(tmp_path, engines, "The peer reset the TCP connection [1].")
    answer = rag.query("What is ECONNRESET?", "docs")
    record = answer_record(answer, answerable=True, references=["reset the TCP connection"])
    assert record["status"] == "answered" and record["answerable"] is True
    assert record["valid_citations"] == 1 and record["invalid_citations"] == 0
    assert len(record["citation_lexical_support"]) == 1
    assert record["contains_answer"] == 1.0 and record["exact_match"] == 0.0
    # The answer keeps its "[1]" marker; normalization turns it into an extra token "1".
    assert record["token_f1"] == pytest.approx(0.75)
    assert record["prompt_tokens"] == 10 and record["completion_tokens"] == 5
    assert record["generation_latency_ms"] is not None


def test_abstention_scores_zero_and_unsupported_is_reported(
    tmp_path: Path, engines: list[RAGEngine]
) -> None:
    rag = engine(tmp_path, engines, "No citation here.")
    abstained = answer_record(
        rag.query("What is ECONNRESET?", "empty"), answerable=True, references=["reset"]
    )
    assert abstained["status"] == "abstained"
    assert abstained["contains_answer"] == 0.0 and abstained["exact_match"] == 0.0
    assert abstained["prompt_tokens"] == 0 and abstained["generation_latency_ms"] is None
    unsupported = answer_record(
        rag.query("What is ECONNRESET?", "docs"), answerable=True, references=[]
    )
    assert unsupported["status"] == "unsupported" and "contains_answer" not in unsupported


def record(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "answered",
        "text": "",
        "answerable": True,
        "valid_citations": 0,
        "invalid_citations": 0,
        "context_tokens": 0,
        "citation_lexical_support": [],
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "generation_latency_ms": None,
    }
    return base | fields


def test_summary_of_records() -> None:
    records = [
        record(
            valid_citations=1,
            citation_lexical_support=[0.9],
            context_tokens=20,
            prompt_tokens=10,
            completion_tokens=5,
            exact_match=1.0,
            token_f1=1.0,
            contains_answer=1.0,
        ),
        record(status="abstained", exact_match=0.0, token_f1=0.0, contains_answer=0.0),
        record(
            status="unsupported",
            invalid_citations=1,
            context_tokens=10,
            prompt_tokens=10,
            completion_tokens=5,
        ),
        record(status="abstained", answerable=False),
    ]
    assert summarize_answers(records) == {
        "answers": 4,
        "answerable": 3,
        "unanswerable": 1,
        "scored_answers": 2,
        "exact_match": 0.5,
        "token_f1": 0.5,
        "contains_answer": 0.5,
        "contains_answer_when_answered": 1.0,
        "citation_validity": 0.5,
        "mean_citation_lexical_support": 0.9,
        "low_support_citation_rate": 0.0,
        "unsupported_rate": 0.3333,
        "false_abstention_rate": 0.3333,
        "correct_abstention_rate": 1.0,
        "mean_context_tokens": 7.5,
        "prompt_tokens": 20,
        "completion_tokens": 10,
    }


def test_summary_without_records() -> None:
    summary = summarize_answers([])
    assert summary["answers"] == 0 and summary["contains_answer"] is None
    assert summary["citation_validity"] is None and summary["prompt_tokens"] == 0
```

Append to `tests/unit/test_metrics.py` (and add `latency_summary` to its import from `rag_engine.evaluation.metrics`):

```python
def test_latency_summary() -> None:
    assert latency_summary([]) == {}
    assert latency_summary([1.0, 2.0, 3.0, 4.0]) == {
        "mean_ms": 2.5,
        "p50_ms": 2.5,
        "p95_ms": 3.85,
        "max_ms": 4.0,
    }
```

Run: `uv run pytest tests/unit/test_answers.py tests/unit/test_metrics.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rag_engine.evaluation.answers'` and an import error for `latency_summary`.

- [ ] **Step 2: Add `latency_summary` to `src/rag_engine/evaluation/metrics.py`**

Append after `percentile`:

```python
def latency_summary(values: Sequence[float]) -> dict[str, float]:
    """Mean, p50, p95 and max of latencies in milliseconds; empty when there are none."""
    if not values:
        return {}
    return {
        "mean_ms": round(sum(values) / len(values), 3),
        "p50_ms": round(percentile(values, 50), 3),
        "p95_ms": round(percentile(values, 95), 3),
        "max_ms": round(max(values), 3),
    }
```

- [ ] **Step 3: Create `src/rag_engine/evaluation/answers.py`**

```python
"""Answer scoring shared by the benchmark runner and live evaluation.

:func:`answer_record` scores one answer and :func:`summarize_answers` aggregates records. A record
holds every field the summary needs, so a summary can be recomputed from stored records.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.core.models import Answer, AnswerStatus
from rag_engine.evaluation.metrics import answer_contains, exact_match, token_f1

LOW_SUPPORT = 0.5
_ABSTAINED = AnswerStatus.ABSTAINED.value
_UNSUPPORTED = AnswerStatus.UNSUPPORTED.value


def answer_record(
    answer: Answer, *, answerable: bool, references: Sequence[str]
) -> dict[str, Any]:
    """Score one answer.

    An abstention on an answerable question scores 0 on the accuracy metrics, so declining to
    answer is never rewarded.
    """
    generation = answer.generation
    record: dict[str, Any] = {
        "status": answer.status.value,
        "text": answer.text,
        "answerable": answerable,
        "valid_citations": len(answer.citations),
        "invalid_citations": len(answer.invalid_citation_markers),
        "context_tokens": answer.context.token_count,
        "citation_lexical_support": [
            c.lexical_support for c in answer.citations if c.lexical_support is not None
        ],
        "prompt_tokens": (generation.usage.prompt_tokens or 0) if generation else 0,
        "completion_tokens": (generation.usage.completion_tokens or 0) if generation else 0,
        "generation_latency_ms": generation.latency_ms if generation else None,
    }
    if answerable and references:
        text = "" if answer.status is AnswerStatus.ABSTAINED else answer.text
        record["exact_match"] = exact_match(text, references)
        record["token_f1"] = token_f1(text, references)
        record["contains_answer"] = answer_contains(text, references)
    return record


def _ratio(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _mean(records: Sequence[Mapping[str, Any]], key: str) -> float | None:
    return _ratio(sum(r[key] for r in records), len(records))


def _with_status(records: Sequence[Mapping[str, Any]], status: str) -> int:
    return sum(1 for r in records if r["status"] == status)


def summarize_answers(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate answer records into the metrics reported by benchmarks and live runs."""
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    scored = [r for r in answerable if "exact_match" in r]
    answered_scored = [r for r in scored if r["status"] != _ABSTAINED]
    supports = [s for r in records for s in r["citation_lexical_support"]]
    valid = sum(r["valid_citations"] for r in records)
    cited = valid + sum(r["invalid_citations"] for r in records)
    return {
        "answers": len(records),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "scored_answers": len(scored),
        "exact_match": _mean(scored, "exact_match"),
        "token_f1": _mean(scored, "token_f1"),
        "contains_answer": _mean(scored, "contains_answer"),
        "contains_answer_when_answered": _mean(answered_scored, "contains_answer"),
        "citation_validity": _ratio(valid, cited),
        "mean_citation_lexical_support": _ratio(sum(supports), len(supports)),
        "low_support_citation_rate": _ratio(
            sum(1 for s in supports if s < LOW_SUPPORT), len(supports)
        ),
        "unsupported_rate": _ratio(_with_status(answerable, _UNSUPPORTED), len(answerable)),
        "false_abstention_rate": _ratio(_with_status(answerable, _ABSTAINED), len(answerable)),
        "correct_abstention_rate": _ratio(
            _with_status(unanswerable, _ABSTAINED), len(unanswerable)
        ),
        "mean_context_tokens": _mean(records, "context_tokens"),
        "prompt_tokens": sum(r["prompt_tokens"] for r in records),
        "completion_tokens": sum(r["completion_tokens"] for r in records),
    }
```

- [ ] **Step 4: Use them in `src/rag_engine/evaluation/runner.py`**

1. Imports: change `from rag_engine.core.models import AnswerStatus, IngestionStatus` to `from rag_engine.core.models import IngestionStatus`, and replace the `metrics` import block with:

```python
from rag_engine.evaluation.answers import answer_record, summarize_answers
from rag_engine.evaluation.metrics import latency_summary, retrieval_metrics
```

2. Delete the `_latency_summary` function and, in `_evaluate`, change `name: _latency_summary(values)` to `name: latency_summary(values)`.

3. In `_evaluate`, replace `answer_stats: dict[str, float] = defaultdict(float)` with `answer_records: list[dict[str, Any]] = []`, and replace

```python
            if answer is not None:
                row["answer"] = self._score_answer(answer, query, answer_stats, latencies)
```

with

```python
            if answer is not None:
                record = answer_record(
                    answer, answerable=query.answerable, references=query.answers
                )
                answer_records.append(record)
                if answer.generation is not None:
                    latencies["generation"].append(answer.generation.latency_ms)
                row["answer"] = record
```

and `summary["generation"] = self._summarize_answers(answer_stats, engine)` with `summary["generation"] = self._summarize_answers(answer_records, engine)`.

4. Delete `_score_answer` and replace `_summarize_answers` with:

```python
    def _summarize_answers(
        self, records: list[dict[str, Any]], engine: RAGEngine
    ) -> dict[str, Any]:
        summary = summarize_answers(records)
        model = engine.generator.model if engine.generator else None
        price = self.config.pricing.get(model or "")
        if price:
            summary["estimated_cost_usd"] = round(
                summary["prompt_tokens"] / 1e6 * price.get("input_per_million", 0.0)
                + summary["completion_tokens"] / 1e6 * price.get("output_per_million", 0.0),
                6,
            )
            summary["pricing_used"] = price
        return summary
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/unit/test_answers.py tests/unit/test_metrics.py tests/integration/test_benchmark_runner.py -q`
Expected: all pass. Then run the full task check from the conventions.

- [ ] **Step 6: Commit**

```bash
git add src/rag_engine/evaluation tests/unit/test_answers.py tests/unit/test_metrics.py
git commit -m "Share answer scoring between the benchmark runner and live evaluation"
```

---

### Task 2: Errors and settings

**Files:**
- Modify: `src/rag_engine/core/errors.py`, `src/rag_engine/api/app.py`, `src/rag_engine/config.py`
- Create: `tests/unit/test_eval_errors_settings.py`

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_eval_errors_settings.py`:

```python
"""Error statuses and settings used by live evaluation."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_settings
from rag_engine.api.app import status_for
from rag_engine.core.errors import (
    EvalSetRejectedError,
    EvaluationBusyError,
    PayloadTooLargeError,
)


def test_error_statuses_and_details() -> None:
    problems = [{"line": 2, "message": "question is required"}]
    rejected = EvalSetRejectedError(problems)
    assert status_for(rejected) == 422 and rejected.code == "eval_set_rejected"
    assert rejected.details == problems and "1 problem" in str(rejected)
    assert status_for(EvaluationBusyError()) == 409
    assert EvaluationBusyError().code == "evaluation_busy"
    assert status_for(PayloadTooLargeError("too big")) == 413


def test_evaluation_settings(tmp_path: Path) -> None:
    assert make_settings(tmp_path).evaluation.max_set_items == 1000
    assert make_settings(tmp_path, evaluation={"max_set_items": 5}).evaluation.max_set_items == 5
    with pytest.raises(ValueError, match="max_set_items"):
        make_settings(tmp_path, evaluation={"max_set_items": 0})
```

Run: `uv run pytest tests/unit/test_eval_errors_settings.py -q`
Expected: FAIL, `ImportError: cannot import name 'EvalSetRejectedError'`.

- [ ] **Step 2: Extend `src/rag_engine/core/errors.py`**

Give the base class a `details` attribute:

```python
class RagEngineError(Exception):
    code = "internal_error"
    details: list[dict[str, object]] | None = None
    """Structured information for clients, such as every problem found in an upload."""
```

Append after `ConflictError`:

```python
class EvaluationBusyError(ConflictError):
    code = "evaluation_busy"

    def __init__(self) -> None:
        super().__init__(
            "another evaluation run is in progress; wait for it to finish or cancel it"
        )


class PayloadTooLargeError(RagEngineError):
    code = "payload_too_large"
```

Append after `DocumentRejectedError`:

```python
class EvalSetRejectedError(InvalidInputError):
    """An uploaded evaluation set failed validation; ``details`` lists every problem."""

    code = "eval_set_rejected"

    def __init__(self, problems: list[dict[str, object]]) -> None:
        count = len(problems)
        super().__init__(
            f"the evaluation set was rejected: {count} problem{'s' if count != 1 else ''}; "
            "see details"
        )
        self.details = problems
```

- [ ] **Step 3: Use them in `src/rag_engine/api/app.py`**

1. Delete the local `class PayloadTooLargeError(RagEngineError)` and import `EvalSetRejectedError` and `PayloadTooLargeError` from `rag_engine.core.errors` (keep the import list sorted).
2. In `status_for`, add `(EvalSetRejectedError, 422),` directly after `(DocumentRejectedError, 422),` (it must come before `(InvalidInputError, 400)`).
3. In `engine_error`, pass the details: `return _error(exc.code, str(exc), status, request, exc.details)`.

- [ ] **Step 4: Add the settings section to `src/rag_engine/config.py`**

After `LoggingSettings`:

```python
class EvaluationSettings(_Section):
    max_set_items: int = Field(
        default=1000, ge=1, le=100_000, description="Most questions one evaluation set may hold."
    )
```

In `Settings`, after `api`: `evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)`.

- [ ] **Step 5: Run and commit**

Run the task check from the conventions. Expected: all pass.

```bash
git add src/rag_engine/core/errors.py src/rag_engine/api/app.py src/rag_engine/config.py tests/unit/test_eval_errors_settings.py
git commit -m "Add the evaluation errors and settings"
```

---

### Task 3: Evaluation sets

**Files:**
- Create: `src/rag_engine/evaluation/sets.py`, `tests/unit/test_eval_sets.py`

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_eval_sets.py`:

```python
"""Parsing and validating evaluation sets."""

from __future__ import annotations

import pytest

from rag_engine.core.errors import EvalSetRejectedError
from rag_engine.evaluation.sets import EvalItem, parse_eval_set, relevant_keys


def parse(text: str, filename: str = "set.jsonl", max_items: int = 1000) -> list[EvalItem]:
    return parse_eval_set(text.encode("utf-8"), filename, None, max_items=max_items)


def problems(
    text: str, filename: str = "set.jsonl", max_items: int = 1000
) -> list[dict[str, object]] | None:
    with pytest.raises(EvalSetRejectedError) as info:
        parse(text, filename, max_items)
    return info.value.details


def test_jsonl_items_with_defaults() -> None:
    items = parse(
        '{"question": "What is ECONNRESET?", "relevant": ["errors.md"]}\n'
        "\n"
        '{"id": "t", "question": "Timeouts?", "relevant": {"timeouts.md": 2, "errors.md": 1},'
        ' "answers": ["did not answer"]}\n'
        '{"question": "Office wifi?", "answerable": false}\n'
    )
    assert [item.id for item in items] == ["q1", "t", "q3"]
    assert items[0].relevant == {"errors.md": 1} and items[0].answerable
    assert items[1].relevant == {"timeouts.md": 2, "errors.md": 1}
    assert items[1].answers == ["did not answer"]
    assert items[2].relevant == {} and not items[2].answerable


def test_csv_items() -> None:
    items = parse(
        "id,question,relevant,answers,answerable\n"
        "r,What is ECONNRESET?,errors.md:2;timeouts.md,reset|RST,\n"
        ",Office wifi?,,,false\n",
        "set.csv",
    )
    assert items[0] == EvalItem(
        id="r",
        question="What is ECONNRESET?",
        relevant={"errors.md": 2, "timeouts.md": 1},
        answers=["reset", "RST"],
        answerable=True,
    )
    assert items[1].id == "q2" and items[1].answerable is False and items[1].relevant == {}


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('{"relevant": ["a.md"]}', "question is required"),
        (
            '{"question": "' + "x" * 4001 + '", "relevant": ["a.md"]}',
            "question is longer than 4000 characters",
        ),
        (
            '{"id": 7, "question": "q", "relevant": ["a.md"]}',
            "id must be a non-empty string of at most 128 characters",
        ),
        (
            '{"question": "q", "relevant": "a.md"}',
            "relevant must be a list of source keys or an object mapping source keys to grades",
        ),
        (
            '{"question": "q", "relevant": {"a.md": 0}}',
            "grade for 'a.md' must be an integer of at least 1",
        ),
        (
            '{"question": "q", "relevant": {"a.md": true}}',
            "grade for 'a.md' must be an integer of at least 1",
        ),
        ('{"question": "q"}', "an answerable question needs at least one relevant document"),
        (
            '{"question": "q", "relevant": ["a.md"], "answerable": false}',
            "an unanswerable question cannot have relevant documents",
        ),
        (
            '{"question": "q", "relevant": ["a.md"], "answers": "x"}',
            "answers must be a list of strings",
        ),
        (
            '{"question": "q", "relevant": ["a.md"], "answerable": "yes"}',
            "answerable must be true or false",
        ),
        ('{"question": "q", "relevant": ["a.md"], "grade": 1}', "unknown field 'grade'"),
        ("[1, 2]", "each line must be a JSON object"),
        ("{not json", "invalid JSON: Expecting property name enclosed in double quotes"),
    ],
)
def test_jsonl_problems(line: str, message: str) -> None:
    assert problems(line) == [{"line": 1, "message": message}]


def test_every_problem_is_reported_in_line_order() -> None:
    details = problems(
        '{"question": ""}\n{"question": "ok", "relevant": ["a.md"]}\nnot json\n'
    )
    assert details == [
        {"line": 1, "message": "question is required"},
        {"line": 1, "message": "an answerable question needs at least one relevant document"},
        {"line": 3, "message": "invalid JSON: Expecting value"},
    ]


def test_duplicate_ids_and_limits() -> None:
    assert problems(
        '{"id": "a", "question": "x", "relevant": ["a.md"]}\n'
        '{"id": "a", "question": "y", "relevant": ["a.md"]}'
    ) == [{"line": 2, "message": "duplicate id 'a'"}]
    three = "\n".join('{"question": "x", "relevant": ["a.md"]}' for _ in range(3))
    assert problems(three, max_items=2) == [
        {"line": None, "message": "the set has 3 questions; the limit is 2"}
    ]
    assert problems("\n\n") == [{"line": None, "message": "the set has no questions"}]


def test_file_level_problems() -> None:
    with pytest.raises(EvalSetRejectedError) as info:
        parse_eval_set(b"\xff\xfe", "set.jsonl", None, max_items=10)
    assert info.value.details == [{"line": None, "message": "the file is not valid UTF-8"}]
    assert problems("x", "set.txt") == [
        {"line": None, "message": "upload a .jsonl or .csv file"}
    ]
    by_type = parse_eval_set(
        b'{"question": "x", "relevant": ["a.md"]}', None, "application/x-ndjson", max_items=10
    )
    assert by_type[0].question == "x"


def test_csv_problems() -> None:
    assert problems("id,text\n1,x\n", "set.csv") == [
        {"line": 1, "message": "the header must include a question column"}
    ]
    assert problems("question,grade\nx,1\n", "set.csv") == [
        {"line": 1, "message": "unknown column 'grade'"}
    ]
    assert problems("question,relevant\nx,a.md,extra\n", "set.csv") == [
        {"line": 2, "message": "the row has more values than the header"}
    ]
    assert problems("question,relevant\nx,a.md:0\n", "set.csv") == [
        {"line": 2, "message": "grade for 'a.md' must be an integer of at least 1"}
    ]
    assert problems("question,relevant,answerable\nx,a.md,maybe\n", "set.csv") == [
        {"line": 2, "message": "answerable must be true or false"}
    ]


def test_relevant_keys_lists_items_per_document() -> None:
    items = parse(
        '{"id": "a", "question": "x", "relevant": ["e.md", "t.md"]}\n'
        '{"id": "b", "question": "y", "relevant": ["e.md"]}'
    )
    assert relevant_keys(items) == {"e.md": ["a", "b"], "t.md": ["a"]}
```

Run: `uv run pytest tests/unit/test_eval_sets.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rag_engine.evaluation.sets'`.

- [ ] **Step 2: Create `src/rag_engine/evaluation/sets.py`**

```python
"""Evaluation sets: questions with judged documents, parsed from JSONL or CSV uploads.

Relevance is judged per document by ``source_key``. Document IDs derive from the collection and
the source key, so a judgment survives re-ingestion. Parsing collects every problem with its line
number so a file can be fixed in one pass.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rag_engine.core.errors import EvalSetRejectedError

MAX_ID_LENGTH = 128
MAX_QUESTION_LENGTH = 4000
FIELDS = ("id", "question", "relevant", "answers", "answerable")
_JSONL_TYPES = {"application/jsonl", "application/x-ndjson", "application/x-jsonlines"}
_CSV_TYPES = {"text/csv", "application/csv"}
_RELEVANT_SHAPE = (
    "relevant must be a list of source keys or an object mapping source keys to grades"
)

Problems = list[dict[str, Any]]


class EvalItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    question: str
    relevant: dict[str, int] = Field(default_factory=dict)
    answers: list[str] = Field(default_factory=list)
    answerable: bool = True


def _problem(line: int | None, message: str) -> dict[str, Any]:
    return {"line": line, "message": message}


def _format(filename: str | None, content_type: str | None) -> str | None:
    name = (filename or "").lower()
    if name.endswith((".jsonl", ".ndjson")):
        return "jsonl"
    if name.endswith(".csv"):
        return "csv"
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind in _JSONL_TYPES:
        return "jsonl"
    if kind in _CSV_TYPES:
        return "csv"
    return None


def _jsonl_rows(text: str, problems: Problems) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(_problem(number, f"invalid JSON: {exc.msg}"))
            continue
        if not isinstance(value, dict):
            problems.append(_problem(number, "each line must be a JSON object"))
            continue
        rows.append((number, value))
    return rows


def _csv_relevant(text: str) -> dict[str, object]:
    result: dict[str, object] = {}
    for raw in text.split(";"):
        part = raw.strip()
        if not part:
            continue
        key, separator, grade = part.rpartition(":")
        if separator and key.strip() and grade.strip().isdigit():
            result[key.strip()] = int(grade)
        else:
            result[part] = 1
    return result


def _csv_rows(text: str, problems: Problems) -> list[tuple[int, dict[str, Any]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = reader.fieldnames or []
    if "question" not in header:
        problems.append(_problem(1, "the header must include a question column"))
        return []
    unknown = [column for column in header if column not in FIELDS]
    if unknown:
        problems.extend(_problem(1, f"unknown column '{column}'") for column in unknown)
        return []
    rows: list[tuple[int, dict[str, Any]]] = []
    for record in reader:
        line = reader.line_num
        if None in record:
            problems.append(_problem(line, "the row has more values than the header"))
            continue
        values = {key: (value or "").strip() for key, value in record.items()}
        if not any(values.values()):
            continue
        raw: dict[str, Any] = {"question": values.get("question", "")}
        if values.get("id"):
            raw["id"] = values["id"]
        if values.get("relevant"):
            raw["relevant"] = _csv_relevant(values["relevant"])
        if values.get("answers"):
            raw["answers"] = [a.strip() for a in values["answers"].split("|") if a.strip()]
        if values.get("answerable"):
            flag = values["answerable"].lower()
            raw["answerable"] = {"true": True, "false": False}.get(flag, values["answerable"])
        rows.append((line, raw))
    return rows


def _relevant(value: Any, line: int, problems: Problems) -> dict[str, int] | None:
    if isinstance(value, list):
        if not all(isinstance(key, str) and key.strip() for key in value):
            problems.append(_problem(line, _RELEVANT_SHAPE))
            return None
        return {key.strip(): 1 for key in value}
    if isinstance(value, dict):
        result: dict[str, int] = {}
        for key, grade in value.items():
            if not str(key).strip():
                problems.append(_problem(line, _RELEVANT_SHAPE))
                return None
            if isinstance(grade, bool) or not isinstance(grade, int) or grade < 1:
                problems.append(
                    _problem(line, f"grade for '{key}' must be an integer of at least 1")
                )
                return None
            result[str(key).strip()] = grade
        return result
    problems.append(_problem(line, _RELEVANT_SHAPE))
    return None


def _item(
    raw: Mapping[str, Any], line: int, index: int, problems: Problems
) -> EvalItem | None:
    before = len(problems)
    problems.extend(_problem(line, f"unknown field '{key}'") for key in raw if key not in FIELDS)
    item_id = raw.get("id", f"q{index + 1}")
    if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > MAX_ID_LENGTH:
        problems.append(
            _problem(line, f"id must be a non-empty string of at most {MAX_ID_LENGTH} characters")
        )
    question = raw.get("question")
    if not isinstance(question, str) or not question.strip():
        problems.append(_problem(line, "question is required"))
    elif len(question) > MAX_QUESTION_LENGTH:
        problems.append(
            _problem(line, f"question is longer than {MAX_QUESTION_LENGTH} characters")
        )
    relevant = _relevant(raw.get("relevant", []), line, problems)
    answers = raw.get("answers", [])
    if not isinstance(answers, list) or not all(isinstance(a, str) for a in answers):
        problems.append(_problem(line, "answers must be a list of strings"))
    answerable = raw.get("answerable", True)
    if not isinstance(answerable, bool):
        problems.append(_problem(line, "answerable must be true or false"))
    elif relevant is not None:
        if answerable and not relevant:
            problems.append(
                _problem(line, "an answerable question needs at least one relevant document")
            )
        if not answerable and relevant:
            problems.append(
                _problem(line, "an unanswerable question cannot have relevant documents")
            )
    if len(problems) > before or relevant is None:
        return None
    return EvalItem(
        id=str(item_id).strip(),
        question=str(question).strip(),
        relevant=relevant,
        answers=[a.strip() for a in answers if a.strip()],
        answerable=bool(answerable),
    )


def _reject(problems: Problems) -> EvalSetRejectedError:
    # File-level problems first, then by line; the sort is stable within a line.
    ordered = sorted(problems, key=lambda p: -1 if p["line"] is None else p["line"])
    return EvalSetRejectedError(ordered)


def parse_eval_set(
    data: bytes, filename: str | None, content_type: str | None, *, max_items: int
) -> list[EvalItem]:
    """Parse and validate an upload, or raise ``EvalSetRejectedError`` listing every problem."""
    kind = _format(filename, content_type)
    if kind is None:
        raise _reject([_problem(None, "upload a .jsonl or .csv file")])
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _reject([_problem(None, "the file is not valid UTF-8")]) from None
    problems: Problems = []
    rows = _jsonl_rows(text, problems) if kind == "jsonl" else _csv_rows(text, problems)
    items: list[EvalItem] = []
    seen: set[str] = set()
    for index, (line, raw) in enumerate(rows):
        item = _item(raw, line, index, problems)
        if item is None:
            continue
        if item.id in seen:
            problems.append(_problem(line, f"duplicate id '{item.id}'"))
            continue
        seen.add(item.id)
        items.append(item)
    if not rows and not problems:
        problems.append(_problem(None, "the set has no questions"))
    if len(rows) > max_items:
        problems.append(
            _problem(None, f"the set has {len(rows)} questions; the limit is {max_items}")
        )
    if problems:
        raise _reject(problems)
    return items


def relevant_keys(items: Iterable[EvalItem]) -> dict[str, list[str]]:
    """Map each judged source key to the IDs of the items that cite it."""
    keys: dict[str, list[str]] = {}
    for item in items:
        for key in item.relevant:
            keys.setdefault(key, []).append(item.id)
    return dict(sorted(keys.items()))
```

- [ ] **Step 3: Run and commit**

Run: `uv run pytest tests/unit/test_eval_sets.py -q`, then the task check.
Expected: all pass.

```bash
git add src/rag_engine/evaluation/sets.py tests/unit/test_eval_sets.py
git commit -m "Parse and validate evaluation sets from JSONL and CSV"
```

---

### Task 4: Storage (migration v3)

**Files:**
- Modify: `src/rag_engine/storage/sqlite.py`, `tests/unit/test_lexical_index.py`
- Create: `tests/unit/test_eval_storage.py`

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_eval_storage.py`:

```python
"""SQLite storage of evaluation sets, runs and results."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.core.errors import ConflictError, EvaluationBusyError
from rag_engine.storage.sqlite import MIGRATIONS, SQLiteStore

NOW = "2026-12-01T10:00:00+00:00"


def eval_set(set_id: str = "s1", name: str = "smoke") -> dict[str, Any]:
    return {
        "id": set_id,
        "collection": "docs",
        "name": name,
        "description": None,
        "items": [
            {"id": "q1", "question": "x", "relevant": {"a.md": 1}, "answers": [], "answerable": True}
        ],
        "created_at": NOW,
    }


def run(run_id: str = "r1", set_id: str = "s1") -> dict[str, Any]:
    return {
        "id": run_id,
        "set_id": set_id,
        "collection": "docs",
        "params": {"k_values": [1]},
        "total": 1,
        "created_at": NOW,
    }


@pytest.fixture
def rag(tmp_path: Path) -> Iterator[RAGEngine]:
    engine = make_engine(tmp_path)
    engine.create_collection("docs")
    yield engine
    engine.close()


@pytest.fixture
def store(rag: RAGEngine) -> SQLiteStore:
    return rag.store


def test_schema_version(store: SQLiteStore) -> None:
    assert store.schema_version == len(MIGRATIONS) == 3


def test_sets(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    with pytest.raises(ConflictError):
        store.create_eval_set(eval_set("s2"))
    store.create_eval_set(eval_set("s2", "other"))
    listed = store.list_eval_sets("docs", 10, 0)
    assert [s["id"] for s in listed] == ["s2", "s1"] and "items" not in listed[0]
    assert listed[0]["item_count"] == 1
    found = store.get_eval_set("docs", "s1")
    assert found is not None and found["items"][0]["id"] == "q1"
    assert store.get_eval_set("other", "s1") is None
    assert store.delete_eval_set("docs", "s2")
    assert not store.delete_eval_set("docs", "s2")


def test_one_run_at_a_time_and_its_lifecycle(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    with pytest.raises(EvaluationBusyError):
        store.create_eval_run(run("r2"))
    assert store.unfinished_eval_runs() == ["r1"]
    with pytest.raises(ConflictError):
        store.delete_eval_set("docs", "s1")
    with pytest.raises(ConflictError):
        store.delete_eval_run("r1", "docs")

    assert store.start_eval_run("r1", {"documents": 1}, NOW)
    assert not store.start_eval_run("r1", {}, NOW)  # only a queued run starts
    result = {"position": 0, "item_id": "q1", "metrics": None}
    assert store.add_eval_result("r1", 0, "q1", result, errors=0)
    store.finish_eval_run("r1", "completed", {"questions": 1}, None, NOW)

    got = store.get_eval_run("r1", "docs")
    assert got is not None
    assert got["status"] == "completed" and got["processed"] == 1 and got["errors"] == 0
    assert got["snapshot"] == {"documents": 1} and got["aggregates"] == {"questions": 1}
    assert got["error"] is None and got["started_at"] == NOW and got["finished_at"] == NOW
    assert store.get_eval_run("r1", "elsewhere") is None
    assert store.list_eval_results("r1") == [result]
    assert store.unfinished_eval_runs() == []

    store.create_eval_run(run("r2"))  # the server is free again
    assert [r["id"] for r in store.list_eval_runs("s1", 10, 0)] == ["r2", "r1"]
    assert store.delete_eval_run("r1", "docs") and store.get_eval_run("r1") is None
    assert not store.delete_eval_run("r1", "docs")


def test_deleting_the_collection_removes_sets_runs_and_results(
    rag: RAGEngine, store: SQLiteStore
) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    store.start_eval_run("r1", {}, NOW)
    store.add_eval_result("r1", 0, "q1", {"position": 0}, errors=0)
    rag.delete_collection("docs")
    assert store.get_eval_run("r1") is None
    assert not store.add_eval_result("r1", 1, "q2", {"position": 1}, errors=0)
    assert store.list_eval_results("r1") == []
```

In `tests/unit/test_lexical_index.py`, change `assert store.schema_version == len(MIGRATIONS) == 2` to `assert store.schema_version == len(MIGRATIONS) == 3`.

Run: `uv run pytest tests/unit/test_eval_storage.py -q`
Expected: FAIL, `AttributeError: 'SQLiteStore' object has no attribute 'create_eval_set'`.

- [ ] **Step 2: Add migration v3**

Append to `MIGRATIONS` in `src/rag_engine/storage/sqlite.py`:

```python
    # v3: live evaluation. Sets belong to a collection; runs and results go with their set.
    """
    CREATE TABLE eval_sets (
        id TEXT PRIMARY KEY,
        collection TEXT NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
        name TEXT NOT NULL,
        description TEXT,
        items TEXT NOT NULL,
        item_count INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (collection, name)
    );
    CREATE TABLE eval_runs (
        id TEXT PRIMARY KEY,
        set_id TEXT NOT NULL REFERENCES eval_sets(id) ON DELETE CASCADE,
        collection TEXT NOT NULL,
        status TEXT NOT NULL,
        params TEXT NOT NULL,
        snapshot TEXT,
        total INTEGER NOT NULL,
        processed INTEGER NOT NULL,
        errors INTEGER NOT NULL,
        aggregates TEXT,
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX eval_runs_set ON eval_runs (set_id, created_at);
    CREATE INDEX eval_runs_status ON eval_runs (status);
    CREATE TABLE eval_results (
        run_id TEXT NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        result TEXT NOT NULL,
        PRIMARY KEY (run_id, position)
    ) WITHOUT ROWID;
    """,
```

- [ ] **Step 3: Delete evaluation data with the collection**

In `delete_collection`, add before the `DELETE FROM collections` statement:

```python
            conn.execute("DELETE FROM eval_sets WHERE collection = ?", (name,))
```

(runs and results follow through their foreign keys).

- [ ] **Step 4: Add the methods**

Add `EvaluationBusyError` to the `rag_engine.core.errors` import. Append to `SQLiteStore`, after the ingestion job methods:

```python
    # -- evaluation ---------------------------------------------------------

    def create_eval_set(self, eval_set: Mapping[str, Any]) -> None:
        try:
            with self._transaction() as conn:
                conn.execute(
                    "INSERT INTO eval_sets VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        eval_set["id"],
                        eval_set["collection"],
                        eval_set["name"],
                        eval_set["description"],
                        json.dumps(eval_set["items"]),
                        len(eval_set["items"]),
                        eval_set["created_at"],
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"An evaluation set named '{eval_set['name']}' already exists."
            ) from exc

    def get_eval_set(
        self, collection: str, set_id: str, *, with_items: bool = True
    ) -> dict[str, Any] | None:
        rows = self._query(
            "SELECT * FROM eval_sets WHERE id = ? AND collection = ?", (set_id, collection)
        )
        return self._eval_set(rows[0], with_items=with_items) if rows else None

    def list_eval_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM eval_sets WHERE collection = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (collection, limit, offset),
        )
        return [self._eval_set(row, with_items=False) for row in rows]

    def delete_eval_set(self, collection: str, set_id: str) -> bool:
        with self._transaction() as conn:
            active = conn.execute(
                "SELECT 1 FROM eval_runs WHERE set_id = ? AND status IN ('queued', 'running')",
                (set_id,),
            ).fetchone()
            if active:
                raise ConflictError("this set has a run in progress; cancel it first")
            deleted = conn.execute(
                "DELETE FROM eval_sets WHERE id = ? AND collection = ?", (set_id, collection)
            ).rowcount
        return deleted > 0

    @staticmethod
    def _eval_set(row: sqlite3.Row, *, with_items: bool) -> dict[str, Any]:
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
        """Insert a queued run unless a run is already queued or running (one at a time)."""
        with self._transaction() as conn:
            busy = conn.execute(
                "SELECT 1 FROM eval_runs WHERE status IN ('queued', 'running')"
            ).fetchone()
            if busy:
                raise EvaluationBusyError()
            conn.execute(
                "INSERT INTO eval_runs (id, set_id, collection, status, params, total, processed, "
                "errors, created_at) VALUES (?, ?, ?, 'queued', ?, ?, 0, 0, ?)",
                (
                    run["id"],
                    run["set_id"],
                    run["collection"],
                    json.dumps(run["params"]),
                    run["total"],
                    run["created_at"],
                ),
            )

    def get_eval_run(self, run_id: str, collection: str | None = None) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM eval_runs WHERE id = ?", (run_id,))
        if not rows or (collection is not None and rows[0]["collection"] != collection):
            return None
        return self._eval_run(rows[0])

    def list_eval_runs(self, set_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM eval_runs WHERE set_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (set_id, limit, offset),
        )
        return [self._eval_run(row) for row in rows]

    def start_eval_run(self, run_id: str, snapshot: Mapping[str, Any], started_at: str) -> bool:
        """Mark a queued run running; False if it is gone or no longer queued."""
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET status = 'running', snapshot = ?, started_at = ? "
                "WHERE id = ? AND status = 'queued'",
                (json.dumps(snapshot), started_at, run_id),
            ).rowcount
        return updated > 0

    def add_eval_result(
        self,
        run_id: str,
        position: int,
        item_id: str,
        result: Mapping[str, Any],
        *,
        errors: int,
    ) -> bool:
        """Store one question's result and advance the run; False if the run was deleted."""
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE eval_runs SET processed = ?, errors = ? WHERE id = ?",
                (position + 1, errors, run_id),
            ).rowcount
            if not updated:
                return False
            conn.execute(
                "INSERT INTO eval_results VALUES (?, ?, ?, ?)",
                (run_id, position, item_id, json.dumps(result)),
            )
        return True

    def finish_eval_run(
        self,
        run_id: str,
        status: str,
        aggregates: Mapping[str, Any],
        error: Mapping[str, Any] | None,
        finished_at: str,
    ) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE eval_runs SET status = ?, aggregates = ?, error = ?, finished_at = ? "
                "WHERE id = ?",
                (
                    status,
                    json.dumps(aggregates),
                    json.dumps(error) if error is not None else None,
                    finished_at,
                    run_id,
                ),
            )

    def list_eval_results(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT result FROM eval_results WHERE run_id = ? ORDER BY position", (run_id,)
        )
        return [json.loads(row[0]) for row in rows]

    def unfinished_eval_runs(self) -> list[str]:
        rows = self._query(
            "SELECT id FROM eval_runs WHERE status IN ('queued', 'running') ORDER BY created_at"
        )
        return [row[0] for row in rows]

    def delete_eval_run(self, run_id: str, collection: str) -> bool:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM eval_runs WHERE id = ? AND collection = ?",
                (run_id, collection),
            ).fetchone()
            if row is None:
                return False
            if row[0] in ("queued", "running"):
                raise ConflictError("the run is still in progress; cancel it first")
            conn.execute("DELETE FROM eval_runs WHERE id = ?", (run_id,))
        return True

    @staticmethod
    def _eval_run(row: sqlite3.Row) -> dict[str, Any]:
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
```

- [ ] **Step 5: Run and commit**

Run: `uv run pytest tests/unit/test_eval_storage.py tests/unit/test_lexical_index.py -q`, then the task check.
Expected: all pass.

```bash
git add src/rag_engine/storage/sqlite.py tests/unit/test_eval_storage.py tests/unit/test_lexical_index.py
git commit -m "Store evaluation sets, runs and results in SQLite (schema v3)"
```

---

### Task 5: Aggregation and comparison

**Files:**
- Create: `src/rag_engine/evaluation/aggregate.py`, `src/rag_engine/evaluation/compare.py`, `tests/unit/test_eval_aggregate_compare.py`

A per-question result, as Task 6 writes it, has `position` and `item_id`, then either `error: {code, message}`, or `ranked_documents`, `metrics` (a dict, or `null` for unanswerable items), `first_relevant_rank`, `retrieval_latency_ms`, `stage_latency_ms`, `missing_documents`, and for answer runs `answer` (an `answer_record` plus `citations`).

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_eval_aggregate_compare.py`:

```python
"""Aggregating per-question results and comparing two runs."""

from __future__ import annotations

from typing import Any

import pytest

from rag_engine.core.errors import InvalidInputError
from rag_engine.evaluation.aggregate import aggregate_results
from rag_engine.evaluation.compare import compare_runs, is_question_metric


def ok(
    position: int,
    metrics: dict[str, float] | None,
    latency: float = 10.0,
    answer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "position": position,
        "item_id": f"q{position + 1}",
        "metrics": metrics,
        "retrieval_latency_ms": latency,
        "stage_latency_ms": {"sparse": latency / 2},
    }
    if answer is not None:
        result["answer"] = answer
    return result


def failed(position: int) -> dict[str, Any]:
    return {
        "position": position,
        "item_id": f"q{position + 1}",
        "error": {"code": "generation_error", "message": "fake: the model timed out"},
    }


def answer(contains: float, latency: float = 100.0) -> dict[str, Any]:
    return {
        "status": "answered",
        "text": "x",
        "answerable": True,
        "valid_citations": 1,
        "invalid_citations": 0,
        "context_tokens": 10,
        "citation_lexical_support": [0.8],
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "generation_latency_ms": latency,
        "exact_match": 0.0,
        "token_f1": 0.5,
        "contains_answer": contains,
    }


def test_aggregate_retrieval_results() -> None:
    results = [
        ok(0, {"ndcg@10": 1.0, "recall@10": 1.0}, 10.0),
        ok(1, {"ndcg@10": 0.5, "recall@10": 0.0}, 20.0),
        ok(2, None, 30.0),
        failed(3),
    ]
    aggregates = aggregate_results(results, answers=False, partial=False)
    assert aggregates["questions"] == 4 and aggregates["judged"] == 2
    assert aggregates["errors"] == 1 and aggregates["partial"] is False
    assert aggregates["retrieval"] == {"ndcg@10": 0.75, "recall@10": 0.5}
    assert aggregates["latency"]["retrieval_total"]["mean_ms"] == 20.0
    assert aggregates["latency"]["sparse"]["max_ms"] == 15.0
    assert "answers" not in aggregates


def test_aggregate_answer_results() -> None:
    results = [ok(0, {"ndcg@1": 1.0}, answer=answer(1.0)), ok(1, {"ndcg@1": 0.0}, answer=answer(0.0, 300.0))]
    aggregates = aggregate_results(results, answers=True, partial=True)
    assert aggregates["partial"] is True
    assert aggregates["answers"]["contains_answer"] == 0.5
    assert aggregates["answers"]["generation_latency"]["mean_ms"] == 200.0
    assert aggregate_results([], answers=True, partial=False)["answers"]["answers"] == 0


ITEMS = [{"id": f"q{i + 1}", "question": f"question {i + 1}"} for i in range(6)]


def run(run_id: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": run_id,
        "set_id": "s1",
        "status": "completed",
        "params": {"mode": "sparse", "k_values": [1, 10], "answers": False},
        "snapshot": {"collection_revision": 4, "embedding": {"model": "m"}},
        "aggregates": {
            "retrieval": {"ndcg@10": 0.6},
            "latency": {"retrieval_total": {"p50_ms": 10.0, "p95_ms": 20.0}},
        },
    }
    return base | fields


BASE_RESULTS = [
    ok(0, {"ndcg@10": 1.0}),
    ok(1, {"ndcg@10": 0.2}),
    ok(2, {"ndcg@10": 0.6}),
    ok(3, {"ndcg@10": 0.9}),
    ok(4, None),
    ok(5, {"ndcg@10": 0.8}),
]
CANDIDATE_RESULTS = [
    ok(0, {"ndcg@10": 0.5}),
    ok(1, {"ndcg@10": 0.9}),
    ok(2, {"ndcg@10": 0.6005}),
    failed(3),
    ok(4, None),
    ok(5, {"ndcg@10": 0.7}),
]


def test_compare_classifies_questions_and_lists_changes() -> None:
    candidate = run(
        "c",
        params={"mode": "hybrid", "k_values": [1, 10], "answers": False},
        snapshot={"collection_revision": 5, "embedding": {"model": "m"}},
        aggregates={
            "retrieval": {"ndcg@10": 0.65},
            "latency": {"retrieval_total": {"p50_ms": 12.0, "p95_ms": 25.0}},
        },
    )
    comparison = compare_runs(run("b"), candidate, BASE_RESULTS, CANDIDATE_RESULTS, ITEMS)
    assert comparison["metric"] == "ndcg@10"
    questions = comparison["questions"]
    assert [q["item_id"] for q in questions["regressed"]] == ["q1", "q6"]
    assert questions["regressed"][0] == {
        "position": 0,
        "item_id": "q1",
        "question": "question 1",
        "base": 1.0,
        "candidate": 0.5,
        "difference": -0.5,
    }
    assert [q["item_id"] for q in questions["improved"]] == ["q2"]
    assert [q["item_id"] for q in questions["unchanged"]] == ["q3"]
    assert [q["item_id"] for q in questions["errors"]] == ["q4"]
    assert questions["errors"][0]["candidate_error"]["code"] == "generation_error"
    assert comparison["unscored"] == 1
    assert comparison["metrics"] == [
        {"name": "ndcg@10", "base": 0.6, "candidate": 0.65, "difference": 0.05},
        {"name": "retrieval_latency_p50_ms", "base": 10.0, "candidate": 12.0, "difference": 2.0},
        {"name": "retrieval_latency_p95_ms", "base": 20.0, "candidate": 25.0, "difference": 5.0},
    ]
    assert comparison["snapshot_changes"] == [
        {"field": "collection_revision", "base": 4, "candidate": 5}
    ]
    assert comparison["parameter_changes"] == [
        {"field": "mode", "base": "sparse", "candidate": "hybrid"}
    ]


def test_compare_defaults_to_contains_answer_when_both_scored_answers() -> None:
    params = {"mode": "sparse", "k_values": [1], "answers": True}
    base = [ok(0, {"ndcg@1": 1.0}, answer=answer(1.0))]
    candidate = [ok(0, {"ndcg@1": 1.0}, answer=answer(0.0))]
    comparison = compare_runs(
        run("b", params=params), run("c", params=params), base, candidate, ITEMS[:1]
    )
    assert comparison["metric"] == "contains_answer"
    assert [q["item_id"] for q in comparison["questions"]["regressed"]] == ["q1"]


def test_compare_refuses_runs_it_cannot_compare() -> None:
    with pytest.raises(InvalidInputError, match="same evaluation set"):
        compare_runs(run("b"), run("c", set_id="s2"), BASE_RESULTS, BASE_RESULTS, ITEMS)
    with pytest.raises(InvalidInputError, match="has not finished"):
        compare_runs(run("b"), run("c", status="running"), BASE_RESULTS, BASE_RESULTS, ITEMS)
    with pytest.raises(InvalidInputError, match="not available in both runs"):
        compare_runs(run("b"), run("c"), BASE_RESULTS, BASE_RESULTS, ITEMS, metric="ndcg@5")


def test_question_metrics() -> None:
    assert is_question_metric("ndcg@10") and is_question_metric("contains_answer")
    assert not is_question_metric("citation_validity") and not is_question_metric("ndcg")
```

Run: `uv run pytest tests/unit/test_eval_aggregate_compare.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rag_engine.evaluation.aggregate'`.

- [ ] **Step 2: Create `src/rag_engine/evaluation/aggregate.py`**

```python
"""Aggregate a run's per-question results.

Aggregates are always computed from stored results, so a run interrupted by a restart gets the
same summary as one that ended normally.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.evaluation.answers import summarize_answers
from rag_engine.evaluation.metrics import latency_summary


def aggregate_results(
    results: Sequence[Mapping[str, Any]], *, answers: bool, partial: bool
) -> dict[str, Any]:
    """Means over questions that did not fail; latency summaries; answer metrics if scored."""
    ok = [r for r in results if "error" not in r]
    judged = [r for r in ok if r.get("metrics")]
    names = sorted({name for r in judged for name in r["metrics"]})
    latencies: dict[str, list[float]] = defaultdict(list)
    for r in ok:
        latencies["retrieval_total"].append(r["retrieval_latency_ms"])
        for stage, value in r["stage_latency_ms"].items():
            latencies[stage].append(value)
    aggregates: dict[str, Any] = {
        "questions": len(results),
        "judged": len(judged),
        "errors": len(results) - len(ok),
        "partial": partial,
        "retrieval": {
            name: round(sum(r["metrics"][name] for r in judged) / len(judged), 4)
            for name in names
        },
        "latency": {name: latency_summary(values) for name, values in sorted(latencies.items())},
    }
    if answers:
        records = [r["answer"] for r in ok if "answer" in r]
        summary = summarize_answers(records)
        summary["generation_latency"] = latency_summary(
            [r["generation_latency_ms"] for r in records if r["generation_latency_ms"] is not None]
        )
        aggregates["answers"] = summary
    return aggregates
```

- [ ] **Step 3: Create `src/rag_engine/evaluation/compare.py`**

```python
"""Compare two runs of one evaluation set.

Questions are classified on one per-question metric; aggregate metrics, snapshots and parameters
are diffed so a reader can tell whether the collection, the models or only the settings changed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.core.errors import InvalidInputError

ANSWER_METRICS = (
    "exact_match",
    "token_f1",
    "contains_answer",
    "contains_answer_when_answered",
    "citation_validity",
    "mean_citation_lexical_support",
    "low_support_citation_rate",
    "unsupported_rate",
    "false_abstention_rate",
    "correct_abstention_rate",
)
QUESTION_ANSWER_METRICS = ("exact_match", "token_f1", "contains_answer")
UNCHANGED_BELOW = 0.001
_RETRIEVAL_METRIC = re.compile(r"^(recall|precision|mrr|ndcg|hit_rate)@\d+$")
_ACTIVE = ("queued", "running")


def is_question_metric(name: str) -> bool:
    """Whether ``name`` is scored per question (and can sort results or classify questions)."""
    return bool(_RETRIEVAL_METRIC.match(name)) or name in QUESTION_ANSWER_METRICS


def question_value(result: Mapping[str, Any], metric: str) -> float | None:
    if metric in QUESTION_ANSWER_METRICS:
        value = (result.get("answer") or {}).get(metric)
    else:
        value = (result.get("metrics") or {}).get(metric)
    return None if value is None else float(value)


def _available(results: Sequence[Mapping[str, Any]]) -> set[str]:
    names: set[str] = set()
    for r in results:
        names.update((r.get("metrics") or {}).keys())
        names.update(m for m in QUESTION_ANSWER_METRICS if m in (r.get("answer") or {}))
    return names


def _flatten(value: Mapping[str, Any] | None, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, item in (value or {}).items():
        name = f"{prefix}{key}"
        if isinstance(item, Mapping):
            flat.update(_flatten(item, f"{name}."))
        else:
            flat[name] = item
    return flat


def _changes(
    base: Mapping[str, Any] | None, candidate: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    b, c = _flatten(base), _flatten(candidate)
    return [
        {"field": key, "base": b.get(key), "candidate": c.get(key)}
        for key in sorted(b.keys() | c.keys())
        if b.get(key) != c.get(key)
    ]


def _aggregate_values(aggregates: Mapping[str, Any] | None) -> dict[str, float]:
    aggregates = aggregates or {}
    values: dict[str, float] = dict(aggregates.get("retrieval", {}))
    answers = aggregates.get("answers") or {}
    values.update({m: answers[m] for m in ANSWER_METRICS if answers.get(m) is not None})
    latency = aggregates.get("latency", {}).get("retrieval_total", {})
    for key in ("p50_ms", "p95_ms"):
        if key in latency:
            values[f"retrieval_latency_{key}"] = latency[key]
    return values


def _default_metric(base: Mapping[str, Any], candidate: Mapping[str, Any]) -> str:
    if base["params"].get("answers") and candidate["params"].get("answers"):
        return "contains_answer"
    common = set(base["params"]["k_values"]) & set(candidate["params"]["k_values"])
    if not common:
        raise InvalidInputError("the two runs have no k value in common; choose one with metric=")
    return f"ndcg@{max(common)}"


def compare_runs(
    base: Mapping[str, Any],
    candidate: Mapping[str, Any],
    base_results: Sequence[Mapping[str, Any]],
    candidate_results: Sequence[Mapping[str, Any]],
    items: Sequence[Mapping[str, Any]],
    metric: str | None = None,
) -> dict[str, Any]:
    if base["set_id"] != candidate["set_id"]:
        raise InvalidInputError("both runs must belong to the same evaluation set")
    for run in (base, candidate):
        if run["status"] in _ACTIVE:
            raise InvalidInputError(f"run {run['id']} has not finished")
    metric = metric or _default_metric(base, candidate)
    if metric not in _available(base_results) & _available(candidate_results):
        raise InvalidInputError(f"metric '{metric}' is not available in both runs")

    before = {r["position"]: r for r in base_results}
    after = {r["position"]: r for r in candidate_results}
    groups: dict[str, list[dict[str, Any]]] = {
        "regressed": [],
        "improved": [],
        "unchanged": [],
        "errors": [],
    }
    unscored = 0
    for position, item in enumerate(items):
        b, c = before.get(position), after.get(position)
        if b is None or c is None:
            continue  # not reached by a cancelled or interrupted run
        entry: dict[str, Any] = {
            "position": position,
            "item_id": item["id"],
            "question": item["question"],
        }
        if "error" in b or "error" in c:
            groups["errors"].append(
                entry | {"base_error": b.get("error"), "candidate_error": c.get("error")}
            )
            continue
        base_value, candidate_value = question_value(b, metric), question_value(c, metric)
        if base_value is None or candidate_value is None:
            unscored += 1
            continue
        difference = round(candidate_value - base_value, 4)
        entry |= {"base": base_value, "candidate": candidate_value, "difference": difference}
        if abs(candidate_value - base_value) < UNCHANGED_BELOW:
            groups["unchanged"].append(entry)
        elif difference < 0:
            groups["regressed"].append(entry)
        else:
            groups["improved"].append(entry)
    groups["regressed"].sort(key=lambda e: (e["difference"], e["position"]))
    groups["improved"].sort(key=lambda e: (-e["difference"], e["position"]))

    base_values = _aggregate_values(base["aggregates"])
    candidate_values = _aggregate_values(candidate["aggregates"])
    metrics = [
        {
            "name": name,
            "base": base_values[name],
            "candidate": candidate_values[name],
            "difference": round(candidate_values[name] - base_values[name], 4),
        }
        for name in sorted(base_values.keys() & candidate_values.keys())
    ]
    return {
        "base": base["id"],
        "candidate": candidate["id"],
        "set_id": base["set_id"],
        "metric": metric,
        "metrics": metrics,
        "snapshot_changes": _changes(base.get("snapshot"), candidate.get("snapshot")),
        "parameter_changes": _changes(base.get("params"), candidate.get("params")),
        "questions": groups,
        "unscored": unscored,
    }
```

- [ ] **Step 4: Run and commit**

Run: `uv run pytest tests/unit/test_eval_aggregate_compare.py -q`, then the task check (run `uv run ruff format src tests` first; the test file has a long line it will wrap).
Expected: all pass.

```bash
git add src/rag_engine/evaluation/aggregate.py src/rag_engine/evaluation/compare.py tests/unit/test_eval_aggregate_compare.py
git commit -m "Aggregate evaluation results and compare two runs"
```

---

### Task 6: The live evaluator

**Files:**
- Create: `src/rag_engine/evaluation/live.py`, `tests/integration/test_live_evaluation.py`

- [ ] **Step 1: Write the failing tests**

`tests/integration/test_live_evaluation.py`:

```python
"""Live evaluation against an in-process engine with offline models."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine, __version__
from rag_engine.core.errors import (
    ConfigurationError,
    EvaluationBusyError,
    GenerationError,
    InvalidInputError,
)
from rag_engine.core.models import ChatMessage
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.live import LiveEvaluator, RunParams
from rag_engine.evaluation.sets import EvalItem

DOCS = {
    "errors.md": "# Errors\n\nECONNRESET means the peer reset the TCP connection.",
    "timeouts.md": "# Timeouts\n\nETIMEDOUT means the peer did not answer in time.",
    "keys.md": "# Keys\n\nAPI keys are rotated every ninety days.",
}
RESET = EvalItem(
    id="reset",
    question="What does ECONNRESET mean?",
    relevant={"errors.md": 1},
    answers=["reset the TCP connection"],
)
TIMEOUT = EvalItem(
    id="timeout",
    question="What does ETIMEDOUT mean?",
    relevant={"timeouts.md": 1, "gone.md": 1},
    answers=["did not answer in time"],
)
UNANSWERABLE = EvalItem(id="quokka", question="quokka zebra habitat", answerable=False)
SPARSE: dict[str, Any] = {"mode": "sparse", "k_values": [1, 3]}
REPLY = "The peer reset the TCP connection [1]."

Prepared = tuple[RAGEngine, LiveEvaluator, str]


@pytest.fixture
def prepare(tmp_path: Path) -> Iterator[Callable[..., Prepared]]:
    engines: list[RAGEngine] = []

    def build(
        generator: FakeGenerator | None = None,
        items: Sequence[EvalItem] = (RESET, TIMEOUT, UNANSWERABLE),
    ) -> Prepared:
        rag = make_engine(tmp_path / f"e{len(engines)}", generator=generator)
        engines.append(rag)
        rag.create_collection("docs")
        rag.ingest_sources(
            "docs",
            [
                IngestionSource(data=text.encode(), filename=key, source_key=key)
                for key, text in DOCS.items()
            ],
        )
        evaluator = LiveEvaluator(rag)
        created = evaluator.create_set("docs", "smoke", None, list(items))
        return rag, evaluator, created["id"]

    yield build
    for rag in engines:
        rag.close()


def run(evaluator: LiveEvaluator, set_id: str, **params: Any) -> dict[str, Any]:
    started = evaluator.start("docs", set_id, RunParams(**params))
    evaluator.execute(started["id"])
    return evaluator.require_run("docs", started["id"])


def fail_on(word: str) -> Callable[[Sequence[ChatMessage]], str]:
    def respond(messages: Sequence[ChatMessage]) -> str:
        if word in messages[-1].content:
            raise GenerationError("fake", "timeout", "the model timed out")
        return REPLY

    return respond


def test_retrieval_run_scores_each_question(prepare: Callable[..., Prepared]) -> None:
    rag, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    assert result["status"] == "completed" and result["processed"] == 3
    assert result["errors"] == 0
    reset, timeout, quokka = evaluator.results("docs", result["id"])
    assert reset["ranked_documents"][0]["source_key"] == "errors.md"
    assert reset["metrics"]["recall@1"] == 1.0 and reset["first_relevant_rank"] == 1
    assert timeout["metrics"]["recall@1"] == 0.5
    assert timeout["metrics"]["ndcg@3"] == pytest.approx(0.6131, abs=1e-4)
    assert timeout["missing_documents"] == ["gone.md"]
    assert quokka["metrics"] is None and quokka["first_relevant_rank"] is None

    aggregates = result["aggregates"]
    assert aggregates["questions"] == 3 and aggregates["judged"] == 2
    assert aggregates["partial"] is False and aggregates["retrieval"]["recall@1"] == 0.75
    assert "retrieval_total" in aggregates["latency"] and "answers" not in aggregates

    snapshot = result["snapshot"]
    assert snapshot["documents"] == 3 and snapshot["embedding"]["provider"] == "hashing"
    assert snapshot["generation"] is None and snapshot["rag_engine"] == __version__
    assert snapshot["collection_revision"] == rag.store.collection_revision("docs")


def test_create_set_reports_missing_documents(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, _ = prepare()
    created = evaluator.create_set("docs", " second ", "only timeouts", [TIMEOUT])
    assert created["name"] == "second" and created["item_count"] == 1
    assert created["missing_documents"] == [{"source_key": "gone.md", "item_ids": ["timeout"]}]
    with pytest.raises(InvalidInputError, match="name"):
        evaluator.create_set("docs", "   ", None, [RESET])


def test_answer_run_scores_answers_and_citations(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(REPLY))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    reset, timeout, quokka = evaluator.results("docs", result["id"])
    assert reset["answer"]["contains_answer"] == 1.0
    assert reset["answer"]["citations"][0]["source_key"] == "errors.md"
    assert timeout["answer"]["contains_answer"] == 0.0
    assert timeout["answer"]["citations"][0]["source_key"] == "timeouts.md"
    assert quokka["answer"]["status"] == "abstained"
    answers = result["aggregates"]["answers"]
    assert answers["contains_answer"] == 0.5 and answers["correct_abstention_rate"] == 1.0
    assert result["snapshot"]["generation"] == {"provider": "fake", "model": "fake-model"}


def test_a_failing_question_is_recorded_and_the_run_continues(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("ETIMEDOUT")))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert result["status"] == "completed" and result["errors"] == 1
    assert evaluator.results("docs", result["id"])[1]["error"]["code"] == "generation_error"
    assert result["aggregates"]["errors"] == 1 and result["aggregates"]["judged"] == 1
    failed = evaluator.results("docs", result["id"], errors_only=True)
    assert [r["item_id"] for r in failed] == ["timeout"]


def test_a_run_where_every_question_fails_is_failed(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("")), items=(RESET, TIMEOUT))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert result["status"] == "failed" and result["error"]["code"] == "generation_error"


def test_cancel_stops_after_the_current_question(prepare: Callable[..., Prepared]) -> None:
    holder: dict[str, Any] = {}

    def respond(messages: Sequence[ChatMessage]) -> str:
        holder["evaluator"].cancel("docs", holder["run"])
        return REPLY

    _, evaluator, set_id = prepare(FakeGenerator(respond))
    holder["evaluator"] = evaluator
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    holder["run"] = started["id"]
    evaluator.execute(started["id"])
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "cancelled" and result["processed"] == 1
    assert result["aggregates"]["partial"] is True and result["aggregates"]["questions"] == 1


def test_deleting_the_collection_stops_a_run(prepare: Callable[..., Prepared]) -> None:
    holder: dict[str, Any] = {}

    def respond(messages: Sequence[ChatMessage]) -> str:
        holder["rag"].delete_collection("docs")
        return REPLY

    rag, evaluator, set_id = prepare(FakeGenerator(respond))
    holder["rag"] = rag
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    evaluator.execute(started["id"])
    assert rag.store.get_eval_run(started["id"]) is None


def test_one_run_at_a_time_and_answers_need_a_generator(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare()
    with pytest.raises(ConfigurationError):
        evaluator.start("docs", set_id, RunParams(answers=True))
    evaluator.start("docs", set_id, RunParams())
    with pytest.raises(EvaluationBusyError):
        evaluator.start("docs", set_id, RunParams())


def test_recover_marks_unfinished_runs_interrupted(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    started = evaluator.start("docs", set_id, RunParams())
    assert evaluator.recover() == 1
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "interrupted"
    assert result["aggregates"]["partial"] is True and result["aggregates"]["questions"] == 0


def test_results_sort_weakest_first(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    ordered = evaluator.results("docs", result["id"], sort="ndcg@3")
    assert [r["item_id"] for r in ordered] == ["timeout", "reset", "quokka"]
    with pytest.raises(InvalidInputError):
        evaluator.results("docs", result["id"], sort="bogus")


@pytest.mark.parametrize(
    "params",
    [{"k_values": [0]}, {"k_values": [5, 5]}, {"k_values": []}, {"temperature": 0.2}, {"x": 1}],
)
def test_run_params_validation(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        RunParams(**params)


def test_k_values_are_sorted() -> None:
    assert RunParams(k_values=[10, 1]).k_values == [1, 10]
```

Run: `uv run pytest tests/integration/test_live_evaluation.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rag_engine.evaluation.live'`.

- [ ] **Step 2: Create `src/rag_engine/evaluation/live.py`**

```python
"""Live evaluation: run a stored set against a collection as it is now.

Runs are background jobs persisted in SQLite. Questions are processed in order; each result is
stored as soon as it exists, so a restart loses at most the question in progress. Only one run
is queued or running at a time.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rag_engine import __version__
from rag_engine.core.errors import (
    ConfigurationError,
    ConflictError,
    DocumentNotFoundError,
    InvalidInputError,
    NotFoundError,
    RagEngineError,
)
from rag_engine.core.models import (
    GenerationOptions,
    MetadataFilter,
    RetrievalMode,
    RetrievalResult,
    utc_now,
)
from rag_engine.evaluation.aggregate import aggregate_results
from rag_engine.evaluation.answers import answer_record
from rag_engine.evaluation.compare import compare_runs, is_question_metric, question_value
from rag_engine.evaluation.metrics import retrieval_metrics
from rag_engine.evaluation.sets import EvalItem, relevant_keys

if TYPE_CHECKING:
    from rag_engine.engine import RAGEngine

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "running")
MAX_RETRIEVAL_DEPTH = 200  # RetrievalRequest.top_k is at most 200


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


def _sort_key(result: dict[str, Any], metric: str) -> tuple[int, float, int]:
    if "error" in result:
        return (2, 0.0, result["position"])
    value = question_value(result, metric)
    return (1, 0.0, result["position"]) if value is None else (0, value, result["position"])


class LiveEvaluator:
    """Runs evaluation sets against live collections, one run at a time."""

    def __init__(self, engine: RAGEngine) -> None:
        self.engine = engine
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()

    @property
    def _store(self) -> Any:
        return self.engine.store

    # -- sets ----------------------------------------------------------------

    def create_set(
        self, collection: str, name: str, description: str | None, items: list[EvalItem]
    ) -> dict[str, Any]:
        self.engine.require_collection(collection)
        name = name.strip()
        if not name:
            raise InvalidInputError("the set name must not be blank")
        set_id = uuid.uuid4().hex
        self._store.create_eval_set(
            {
                "id": set_id,
                "collection": collection,
                "name": name,
                "description": description,
                "items": [item.model_dump() for item in items],
                "created_at": utc_now().isoformat(),
            }
        )
        missing = [
            {"source_key": key, "item_ids": ids}
            for key, ids in relevant_keys(items).items()
            if self._store.find_document_by_source(collection, key) is None
        ]
        summary = self.require_set(collection, set_id, with_items=False)
        return summary | {"latest_run": None, "missing_documents": missing}

    def require_set(
        self, collection: str, set_id: str, *, with_items: bool = True
    ) -> dict[str, Any]:
        self.engine.require_collection(collection)
        found: dict[str, Any] | None = self._store.get_eval_set(
            collection, set_id, with_items=with_items
        )
        if found is None:
            raise NotFoundError("evaluation set not found")
        return found

    def list_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        self.engine.require_collection(collection)
        sets: list[dict[str, Any]] = self._store.list_eval_sets(collection, limit, offset)
        for eval_set in sets:
            latest = self._store.list_eval_runs(eval_set["id"], 1, 0)
            eval_set["latest_run"] = latest[0] if latest else None
        return sets

    def delete_set(self, collection: str, set_id: str) -> None:
        self.engine.require_collection(collection)
        if not self._store.delete_eval_set(collection, set_id):
            raise NotFoundError("evaluation set not found")

    # -- runs ----------------------------------------------------------------

    def require_run(self, collection: str, run_id: str) -> dict[str, Any]:
        self.engine.require_collection(collection)
        run: dict[str, Any] | None = self._store.get_eval_run(run_id, collection)
        if run is None:
            raise NotFoundError("evaluation run not found")
        return run

    def list_runs(
        self, collection: str, set_id: str, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        self.require_set(collection, set_id, with_items=False)
        runs: list[dict[str, Any]] = self._store.list_eval_runs(set_id, limit, offset)
        return runs

    def start(self, collection: str, set_id: str, params: RunParams) -> dict[str, Any]:
        """Queue a run. The caller then runs :meth:`execute` in the background."""
        eval_set = self.require_set(collection, set_id, with_items=False)
        if params.answers and self.engine.generator is None:
            raise ConfigurationError(
                "no generation provider is configured; run without answers or configure "
                "[generation]"
            )
        run_id = uuid.uuid4().hex
        self._store.create_eval_run(
            {
                "id": run_id,
                "set_id": set_id,
                "collection": collection,
                "params": params.model_dump(mode="json"),
                "total": eval_set["item_count"],
                "created_at": utc_now().isoformat(),
            }
        )
        return self.require_run(collection, run_id)

    def cancel(self, collection: str, run_id: str) -> dict[str, Any]:
        run = self.require_run(collection, run_id)
        if run["status"] not in ACTIVE:
            raise ConflictError("the run has already ended")
        with self._lock:
            self._cancelled.add(run_id)
        return run

    def delete_run(self, collection: str, run_id: str) -> None:
        self.engine.require_collection(collection)
        if not self._store.delete_eval_run(run_id, collection):
            raise NotFoundError("evaluation run not found")

    def results(
        self,
        collection: str,
        run_id: str,
        *,
        sort: str = "position",
        errors_only: bool = False,
    ) -> list[dict[str, Any]]:
        self.require_run(collection, run_id)
        if sort != "position" and not is_question_metric(sort):
            raise InvalidInputError(
                f"cannot sort by '{sort}'; use position or a per-question metric such as ndcg@10"
            )
        results: list[dict[str, Any]] = self._store.list_eval_results(run_id)
        if errors_only:
            results = [r for r in results if "error" in r]
        if sort != "position":
            results.sort(key=lambda r: _sort_key(r, sort))
        return results

    def compare(
        self, collection: str, base_id: str, candidate_id: str, metric: str | None
    ) -> dict[str, Any]:
        base = self.require_run(collection, base_id)
        candidate = self.require_run(collection, candidate_id)
        eval_set = self.require_set(collection, base["set_id"])
        return compare_runs(
            base,
            candidate,
            self._store.list_eval_results(base_id),
            self._store.list_eval_results(candidate_id),
            eval_set["items"],
            metric,
        )

    def recover(self) -> int:
        """Mark runs a previous process left queued or running as interrupted."""
        run_ids: list[str] = self._store.unfinished_eval_runs()
        for run_id in run_ids:
            run = self._store.get_eval_run(run_id)
            if run is None:
                continue
            aggregates = aggregate_results(
                self._store.list_eval_results(run_id),
                answers=bool(run["params"].get("answers")),
                partial=True,
            )
            self._store.finish_eval_run(
                run_id, "interrupted", aggregates, None, utc_now().isoformat()
            )
        return len(run_ids)

    # -- execution -----------------------------------------------------------

    def execute(self, run_id: str) -> None:
        """Process a queued run to its end. Meant for a background thread."""
        try:
            self._execute(run_id)
        except Exception:
            logger.exception("evaluation run %s failed", run_id)
            run = self._store.get_eval_run(run_id)
            if run is not None:
                self._store.finish_eval_run(
                    run_id,
                    "failed",
                    aggregate_results(
                        self._store.list_eval_results(run_id),
                        answers=bool(run["params"].get("answers")),
                        partial=True,
                    ),
                    {
                        "code": "internal_error",
                        "message": "the evaluation stopped unexpectedly; see the server log",
                    },
                    utc_now().isoformat(),
                )
        finally:
            with self._lock:
                self._cancelled.discard(run_id)

    def _cancel_requested(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._cancelled

    def _execute(self, run_id: str) -> None:
        store = self._store
        run = store.get_eval_run(run_id)
        if run is None:
            return
        params = RunParams.model_validate(run["params"])
        collection = run["collection"]
        eval_set = store.get_eval_set(collection, run["set_id"])
        if eval_set is None:
            return
        if not store.start_eval_run(
            run_id, self.snapshot(collection, params), utc_now().isoformat()
        ):
            return
        items = [EvalItem.model_validate(item) for item in eval_set["items"]]
        missing = {
            key
            for key in relevant_keys(items)
            if store.find_document_by_source(collection, key) is None
        }
        documents: dict[str, tuple[str, str] | None] = {}
        status = "completed"
        errors = 0
        last_error: dict[str, Any] | None = None
        for position, item in enumerate(items):
            if self._cancel_requested(run_id):
                status = "cancelled"
                break
            result = self._evaluate(collection, params, item, position, missing, documents)
            if "error" in result:
                errors += 1
                last_error = result["error"]
            if not store.add_eval_result(run_id, position, item.id, result, errors=errors):
                return  # the run was deleted with its collection
        results = store.list_eval_results(run_id)
        error = None
        if status == "completed" and results and errors == len(results):
            status, error = "failed", last_error
        store.finish_eval_run(
            run_id,
            status,
            aggregate_results(results, answers=params.answers, partial=status == "cancelled"),
            error,
            utc_now().isoformat(),
        )

    def snapshot(self, collection: str, params: RunParams) -> dict[str, Any]:
        """What the run is measured against: the collection's state and the models in use."""
        engine = self.engine
        info = engine.get_collection(collection)
        generator = engine.generator if params.answers else None
        return {
            "collection_revision": engine.store.collection_revision(collection),
            "documents": info.document_count,
            "chunks": info.chunk_count,
            "embedding": {"provider": engine.embedder.provider, "model": engine.embedder.model},
            "reranker": engine.reranker.model if engine.reranker else None,
            "generation": {"provider": generator.provider, "model": generator.model}
            if generator
            else None,
            "rag_engine": __version__,
        }

    def _depth(self, params: RunParams) -> int:
        candidate_k = params.candidate_k or self.engine.settings.retrieval.candidate_k
        return max(1, min(3 * max(params.k_values), candidate_k, MAX_RETRIEVAL_DEPTH))

    def _options(self, params: RunParams) -> GenerationOptions | None:
        if params.temperature is None and params.max_tokens is None:
            return None
        cfg = self.engine.settings.generation
        return GenerationOptions(
            temperature=cfg.temperature if params.temperature is None else params.temperature,
            max_tokens=cfg.max_tokens if params.max_tokens is None else params.max_tokens,
        )

    def _source(
        self, collection: str, document_id: str, cache: dict[str, tuple[str, str] | None]
    ) -> tuple[str, str] | None:
        if document_id not in cache:
            try:
                document = self._store.get_document(collection, document_id)
            except DocumentNotFoundError:
                cache[document_id] = None
            else:
                cache[document_id] = (document.source_key, document.title)
        return cache[document_id]

    def _rank(
        self,
        collection: str,
        retrieval: RetrievalResult,
        limit: int,
        cache: dict[str, tuple[str, str] | None],
    ) -> list[dict[str, Any]]:
        """Map chunk hits to documents; each document's first (best) hit wins."""
        ranked: list[dict[str, Any]] = []
        seen: set[str] = set()
        for hit in retrieval.hits:
            document_id = hit.chunk.metadata.document_id
            if document_id in seen:
                continue
            seen.add(document_id)
            source = self._source(collection, document_id, cache)
            if source is None:
                continue
            ranked.append(
                {
                    "source_key": source[0],
                    "document_id": document_id,
                    "title": source[1],
                    "score": hit.score,
                    "score_kind": hit.score_kind,
                }
            )
            if len(ranked) == limit:
                break
        return ranked

    def _evaluate(
        self,
        collection: str,
        params: RunParams,
        item: EvalItem,
        position: int,
        missing: set[str],
        cache: dict[str, tuple[str, str] | None],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"position": position, "item_id": item.id}
        try:
            retrieval = self.engine.retrieve(
                item.question,
                collection,
                top_k=self._depth(params),
                mode=params.mode,
                filters=params.filters,
                rerank=params.rerank,
                candidate_k=params.candidate_k,
            )
            ranked = self._rank(collection, retrieval, max(params.k_values), cache)
            keys = [document["source_key"] for document in ranked]
            result["ranked_documents"] = ranked
            result["metrics"] = (
                retrieval_metrics(keys, item.relevant, params.k_values) if item.relevant else None
            )
            result["first_relevant_rank"] = next(
                (rank for rank, key in enumerate(keys, start=1) if key in item.relevant), None
            )
            result["retrieval_latency_ms"] = retrieval.trace.total_latency_ms
            result["stage_latency_ms"] = {s.name: s.latency_ms for s in retrieval.trace.stages}
            result["missing_documents"] = sorted(key for key in item.relevant if key in missing)
            if params.answers:
                answer = self.engine.query(
                    item.question,
                    collection,
                    top_k=params.top_k,
                    mode=params.mode,
                    filters=params.filters,
                    rerank=params.rerank,
                    budget_tokens=params.budget_tokens,
                    options=self._options(params),
                )
                record = answer_record(
                    answer, answerable=item.answerable, references=item.answers
                )
                record["citations"] = [
                    {
                        "marker": citation.marker,
                        "source_key": (
                            self._source(collection, citation.document_id, cache) or (None,)
                        )[0],
                        "chunk_id": citation.chunk_id,
                        "lexical_support": citation.lexical_support,
                    }
                    for citation in answer.citations
                ]
                result["answer"] = record
        except RagEngineError as exc:
            return {
                "position": position,
                "item_id": item.id,
                "error": {"code": exc.code, "message": str(exc)},
            }
        return result
```

- [ ] **Step 3: Run and commit**

Run: `uv run pytest tests/integration/test_live_evaluation.py -q`, then the task check.
Expected: all pass. If mypy rejects `_store` typed as `Any`, type it as `SQLiteStore` (imported under `TYPE_CHECKING` from `rag_engine.storage.sqlite`) and drop the redundant annotations on the locals.

```bash
git add src/rag_engine/evaluation/live.py tests/integration/test_live_evaluation.py
git commit -m "Run evaluation sets against live collections"
```

---

### Task 7: Evaluation endpoints

**Files:**
- Modify: `src/rag_engine/api/schemas.py`, `src/rag_engine/api/app.py`
- Create: `src/rag_engine/api/evaluation.py`, `tests/integration/test_evaluation_api.py`

- [ ] **Step 1: Write the failing tests**

`tests/integration/test_evaluation_api.py`:

```python
"""Evaluation endpoints with an injected offline engine."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

DOCS = {
    "errors.md": b"# Errors\n\nECONNRESET means the peer reset the TCP connection.",
    "timeouts.md": b"# Timeouts\n\nETIMEDOUT means the peer did not answer in time.",
}
SET = "\n".join(
    json.dumps(item)
    for item in [
        {"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"]},
        {
            "id": "timeout",
            "question": "What does ETIMEDOUT mean?",
            "relevant": {"timeouts.md": 1, "gone.md": 2},
        },
    ]
).encode()
BASE = "/api/v1/collections/docs"


@contextmanager
def serve(
    tmp_path: Path, *, generator: object | None = None, **api: Any
) -> Iterator[tuple[TestClient, RAGEngine]]:
    rag = make_engine(tmp_path, generator=generator)
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    with TestClient(create_app(settings, engine=rag)) as client:
        yield client, rag
    rag.close()


def seed(client: TestClient, **headers: str) -> str:
    assert client.post("/api/v1/collections", json={"name": "docs"}, headers=headers).status_code == 201
    for name, data in DOCS.items():
        response = client.post(
            "/api/v1/ingestion?wait=true",
            data={"collection": "docs"},
            files=[("files", (name, data, "text/markdown"))],
            headers=headers,
        )
        assert response.status_code == 200, response.text
    return upload(client, "smoke", headers=headers).json()["id"]


def upload(
    client: TestClient, name: str, data: bytes = SET, headers: dict[str, str] | None = None
) -> Any:
    return client.post(
        f"{BASE}/eval-sets",
        data={"name": name, "description": "two questions"},
        files={"file": ("set.jsonl", data, "application/jsonl")},
        headers=headers or {},
    )


def start(client: TestClient, set_id: str, **params: Any) -> dict[str, Any]:
    response = client.post(f"{BASE}/eval-sets/{set_id}/runs", json=params)
    assert response.status_code == 202, response.text
    return response.json()


def test_upload_run_inspect_compare_and_delete(tmp_path: Path) -> None:
    with serve(tmp_path, generator=FakeGenerator("Reset [1].")) as (client, _):
        assert client.post("/api/v1/collections", json={"name": "docs"}).status_code == 201
        for name, data in DOCS.items():
            client.post(
                "/api/v1/ingestion?wait=true",
                data={"collection": "docs"},
                files=[("files", (name, data, "text/markdown"))],
            )
        created = upload(client, "smoke")
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["item_count"] == 2 and body["description"] == "two questions"
        assert body["missing_documents"] == [{"source_key": "gone.md", "item_ids": ["timeout"]}]
        set_id = body["id"]

        listed = client.get(f"{BASE}/eval-sets").json()
        assert listed["items"][0]["name"] == "smoke" and listed["items"][0]["latest_run"] is None
        detail = client.get(f"{BASE}/eval-sets/{set_id}").json()
        assert [item["id"] for item in detail["items"]] == ["reset", "timeout"]

        first = start(client, set_id, mode="sparse", k_values=[1, 3])
        assert first["status"] == "queued"
        run = client.get(f"{BASE}/eval-runs/{first['id']}").json()
        assert run["status"] == "completed" and run["aggregates"]["retrieval"]["recall@1"] == 0.75

        page = client.get(f"{BASE}/eval-runs/{first['id']}/results?sort=ndcg@3&limit=1").json()
        assert page["total"] == 2 and page["next_offset"] == 1
        assert page["items"][0]["item_id"] == "timeout"

        second = start(client, set_id, mode="hybrid", k_values=[1, 3])
        comparison = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        ).json()
        assert comparison["metric"] == "ndcg@3"
        assert {"field": "mode", "base": "sparse", "candidate": "hybrid"} in comparison[
            "parameter_changes"
        ]

        runs = client.get(f"{BASE}/eval-sets/{set_id}/runs").json()["items"]
        assert [r["id"] for r in runs] == [second["id"], first["id"]]
        latest = client.get(f"{BASE}/eval-sets").json()["items"][0]["latest_run"]
        assert latest["id"] == second["id"]

        assert client.delete(f"{BASE}/eval-runs/{first['id']}").status_code == 204
        missing = client.get(f"{BASE}/eval-runs/{first['id']}")
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
        assert client.delete(f"{BASE}/eval-sets/{set_id}").status_code == 204
        assert client.get(f"{BASE}/eval-sets/{set_id}").status_code == 404


def test_rejected_sets_list_every_problem(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        client.post("/api/v1/collections", json={"name": "docs"})
        response = upload(client, "bad", b'{"question": ""}\nnot json\n')
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "eval_set_rejected"
        assert [d["line"] for d in error["details"]] == [1, 1, 2]
        assert upload(client, "smoke").status_code == 201
        duplicate = upload(client, "smoke")
        assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "conflict"
        assert upload(client, "x", headers=None).status_code == 201
        unknown = client.post(
            "/api/v1/collections/nope/eval-sets",
            data={"name": "smoke"},
            files={"file": ("set.jsonl", SET, "application/jsonl")},
        )
        assert unknown.json()["error"]["code"] == "collection_not_found"


def test_busy_server_and_active_runs(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, rag):
        set_id = seed(client)
        rag.store.create_eval_run(
            {
                "id": "queued-run",
                "set_id": set_id,
                "collection": "docs",
                "params": {"k_values": [1], "answers": False},
                "total": 2,
                "created_at": "2026-12-01T10:00:00+00:00",
            }
        )
        busy = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "evaluation_busy"
        assert client.delete(f"{BASE}/eval-sets/{set_id}").status_code == 409
        assert client.delete(f"{BASE}/eval-runs/queued-run").status_code == 409
        cancelled = client.post(f"{BASE}/eval-runs/queued-run/cancel")
        assert cancelled.status_code == 202 and cancelled.json()["id"] == "queued-run"
        compare = client.get(f"{BASE}/eval-runs/compare?base=queued-run&candidate=queued-run")
        assert compare.status_code == 400


def test_parameters_and_generation(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        set_id = seed(client)
        no_model = client.post(f"{BASE}/eval-sets/{set_id}/runs", json={"answers": True})
        assert no_model.status_code == 503
        assert no_model.json()["error"]["code"] == "configuration_error"
        for params in ({"k_values": [0]}, {"temperature": 0.2}, {"unknown": 1}):
            response = client.post(f"{BASE}/eval-sets/{set_id}/runs", json=params)
            assert response.status_code == 422
        run = start(client, set_id)
        assert run["params"]["k_values"] == [1, 5, 10]
        bad_sort = client.get(f"{BASE}/eval-runs/{run['id']}/results?sort=bogus")
        assert bad_sort.status_code == 400


def test_runs_of_different_sets_are_not_compared(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        first_set = seed(client)
        second_set = upload(client, "other").json()["id"]
        first = start(client, first_set, mode="sparse")
        second = start(client, second_set, mode="sparse")
        response = client.get(
            f"{BASE}/eval-runs/compare?base={first['id']}&candidate={second['id']}"
        )
        assert response.status_code == 400 and "same evaluation set" in response.text


def test_collection_scoped_keys_and_upload_limit(tmp_path: Path) -> None:
    keys = [
        {"name": "admin", "sha256": hash_key("admin-key")},
        {"name": "reader", "sha256": hash_key("reader-key"), "collections": ["other"]},
    ]
    with serve(tmp_path, api_keys=keys, max_upload_bytes=64) as (client, _):
        admin = {"X-API-Key": "admin-key"}
        assert client.post("/api/v1/collections", json={"name": "docs"}, headers=admin).status_code == 201
        forbidden = client.get(f"{BASE}/eval-sets", headers={"X-API-Key": "reader-key"})
        assert forbidden.status_code == 403
        too_big = upload(client, "smoke", headers=admin)
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "payload_too_large"


def test_startup_marks_unfinished_runs_interrupted(tmp_path: Path) -> None:
    rag = make_engine(tmp_path)
    app = create_app(rag.settings, engine=rag)
    with TestClient(app) as client:
        set_id = seed(client)
    rag.store.create_eval_run(
        {
            "id": "left-running",
            "set_id": set_id,
            "collection": "docs",
            "params": {"k_values": [1], "answers": False},
            "total": 2,
            "created_at": "2026-12-01T10:00:00+00:00",
        }
    )
    with TestClient(create_app(rag.settings, engine=rag)) as client:
        run = client.get(f"{BASE}/eval-runs/left-running").json()
        assert run["status"] == "interrupted" and run["aggregates"]["partial"] is True
    rag.close()
```

Run: `uv run pytest tests/integration/test_evaluation_api.py -q`
Expected: FAIL, 404 for `POST /api/v1/collections/docs/eval-sets`.

- [ ] **Step 2: Add the response models to `src/rag_engine/api/schemas.py`**

Append:

```python
class EvalRun(BaseModel):
    id: str
    set_id: str
    collection: str
    status: str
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
```

- [ ] **Step 3: Create `src/rag_engine/api/evaluation.py`**

```python
"""Evaluation endpoints: stored sets, runs against the live collection, results, comparison.

All routes live under ``/api/v1/collections/{name}`` and need access to that collection.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Query, UploadFile
from fastapi.responses import Response

from rag_engine.api.schemas import (
    ErrorResponse,
    EvalComparison,
    EvalResultPage,
    EvalRun,
    EvalRunPage,
    EvalSetCreated,
    EvalSetDetail,
    EvalSetPage,
)
from rag_engine.api.security import Principal
from rag_engine.core.errors import PayloadTooLargeError
from rag_engine.evaluation.live import LiveEvaluator, RunParams
from rag_engine.evaluation.sets import parse_eval_set

_BASE = "/api/v1/collections/{name}"


def _page(items: list[Any], limit: int, offset: int) -> dict[str, Any]:
    next_offset = offset + limit if len(items) == limit else None
    return {"items": items, "limit": limit, "offset": offset, "next_offset": next_offset}


def add_evaluation_routes(
    app: FastAPI,
    evaluator: LiveEvaluator,
    principal: Callable[..., Principal],
    *,
    max_upload_bytes: int,
    max_set_items: int,
) -> None:
    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias
    Limit = Annotated[int, Query(ge=1, le=500)]  # noqa: N806 - a type alias
    Offset = Annotated[int, Query(ge=0)]  # noqa: N806 - a type alias

    @app.post(
        f"{_BASE}/eval-sets",
        response_model=EvalSetCreated,
        status_code=201,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}, 413: {"model": ErrorResponse}},
    )
    async def create_eval_set(
        name: str,
        who: Caller,
        file: Annotated[UploadFile, File(description="Questions as JSONL or CSV.")],
        set_name: Annotated[str, Form(alias="name", min_length=1, max_length=100)],
        description: Annotated[str | None, Form(max_length=1000)] = None,
    ) -> dict[str, Any]:
        """Upload an evaluation set. Sets are immutable: upload a new set to change one."""
        who.require(name)
        evaluator.engine.require_collection(name)
        data = await file.read(max_upload_bytes + 1)
        if len(data) > max_upload_bytes:
            raise PayloadTooLargeError(f"the file exceeds {max_upload_bytes} bytes")
        items = parse_eval_set(data, file.filename, file.content_type, max_items=max_set_items)
        return evaluator.create_set(name, set_name, description, items)

    @app.get(f"{_BASE}/eval-sets", response_model=EvalSetPage, tags=["evaluation"])
    def list_eval_sets(
        name: str, who: Caller, limit: Limit = 100, offset: Offset = 0
    ) -> dict[str, Any]:
        """Sets of the collection, newest first, each with its latest run."""
        who.require(name)
        return _page(evaluator.list_sets(name, limit, offset), limit, offset)

    @app.get(f"{_BASE}/eval-sets/{{set_id}}", response_model=EvalSetDetail, tags=["evaluation"])
    def get_eval_set(name: str, set_id: str, who: Caller) -> dict[str, Any]:
        who.require(name)
        return evaluator.require_set(name, set_id)

    @app.delete(f"{_BASE}/eval-sets/{{set_id}}", status_code=204, tags=["evaluation"])
    def delete_eval_set(name: str, set_id: str, who: Caller) -> Response:
        """Delete a set with its runs. Refused while one of its runs is in progress."""
        who.require(name)
        evaluator.delete_set(name, set_id)
        return Response(status_code=204)

    @app.post(
        f"{_BASE}/eval-sets/{{set_id}}/runs",
        response_model=EvalRun,
        status_code=202,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def start_eval_run(
        name: str,
        set_id: str,
        who: Caller,
        background: BackgroundTasks,
        body: RunParams | None = None,
    ) -> dict[str, Any]:
        """Start a run against the collection as it is now. One run at a time per server."""
        who.require(name)
        run = evaluator.start(name, set_id, body or RunParams())
        background.add_task(evaluator.execute, run["id"])
        return run

    @app.get(
        f"{_BASE}/eval-sets/{{set_id}}/runs", response_model=EvalRunPage, tags=["evaluation"]
    )
    def list_eval_runs(
        name: str, set_id: str, who: Caller, limit: Limit = 100, offset: Offset = 0
    ) -> dict[str, Any]:
        who.require(name)
        return _page(evaluator.list_runs(name, set_id, limit, offset), limit, offset)

    # Registered before /eval-runs/{run_id} so that "compare" is not read as a run ID.
    @app.get(
        f"{_BASE}/eval-runs/compare", response_model=EvalComparison, tags=["evaluation"]
    )
    def compare_eval_runs(
        name: str,
        who: Caller,
        base: Annotated[str, Query()],
        candidate: Annotated[str, Query()],
        metric: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Compare two finished runs of one set, question by question."""
        who.require(name)
        return evaluator.compare(name, base, candidate, metric)

    @app.get(f"{_BASE}/eval-runs/{{run_id}}", response_model=EvalRun, tags=["evaluation"])
    def get_eval_run(name: str, run_id: str, who: Caller) -> dict[str, Any]:
        who.require(name)
        return evaluator.require_run(name, run_id)

    @app.get(
        f"{_BASE}/eval-runs/{{run_id}}/results",
        response_model=EvalResultPage,
        tags=["evaluation"],
    )
    def list_eval_results(
        name: str,
        run_id: str,
        who: Caller,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Offset = 0,
        sort: Annotated[str, Query(max_length=64)] = "position",
        filter_: Annotated[Literal["errors"] | None, Query(alias="filter")] = None,
    ) -> dict[str, Any]:
        """Per-question results; ``sort`` by a metric puts the weakest first and errors last."""
        who.require(name)
        results = evaluator.results(name, run_id, sort=sort, errors_only=filter_ == "errors")
        end = offset + limit
        return {
            "items": results[offset:end],
            "limit": limit,
            "offset": offset,
            "next_offset": end if end < len(results) else None,
            "total": len(results),
        }

    @app.post(
        f"{_BASE}/eval-runs/{{run_id}}/cancel",
        response_model=EvalRun,
        status_code=202,
        tags=["evaluation"],
    )
    def cancel_eval_run(name: str, run_id: str, who: Caller) -> dict[str, Any]:
        """Stop a run after the question in progress; its results so far are kept."""
        who.require(name)
        return evaluator.cancel(name, run_id)

    @app.delete(f"{_BASE}/eval-runs/{{run_id}}", status_code=204, tags=["evaluation"])
    def delete_eval_run(name: str, run_id: str, who: Caller) -> Response:
        who.require(name)
        evaluator.delete_run(name, run_id)
        return Response(status_code=204)
```

- [ ] **Step 4: Wire it into `src/rag_engine/api/app.py`**

1. Imports: `from rag_engine.api.evaluation import add_evaluation_routes` and `from rag_engine.evaluation.live import LiveEvaluator`.
2. After `rag = engine or RAGEngine.from_settings(settings)`: `evaluator = LiveEvaluator(rag)`.
3. In `lifespan`, before `yield`: `evaluator.recover()` with a comment that runs left by a previous process are marked interrupted.
4. Before `mount_ui(...)`:

```python
    add_evaluation_routes(
        app,
        evaluator,
        principal,
        max_upload_bytes=api.max_upload_bytes,
        max_set_items=settings.evaluation.max_set_items,
    )
```

- [ ] **Step 5: Run and commit**

Run: `uv run pytest tests/integration/test_evaluation_api.py -q`, then the task check (format first: the test file has lines the formatter wraps).
Expected: all pass. If FastAPI rejects the form field aliased `name` next to the `name` path parameter, keep the public field name `name` and report it; do not rename the API field without updating the spec.

```bash
git add src/rag_engine/api tests/integration/test_evaluation_api.py
git commit -m "Add the evaluation endpoints"
```

---

### Task 8: Documentation and final verification

**Files:**
- Modify: `docs/api/rest.md`, `docs/guides/evaluation.md`, `docs/guides/configuration.md`, `README.md`, `CHANGELOG.md`, `docs/superpowers/specs/2026-12-01-live-evaluation-design.md`

- [ ] **Step 1: REST reference**

In `docs/api/rest.md`:

1. In the error table, add `evaluation_busy` to the 409 row (`` `conflict`, `evaluation_busy` ``) and `eval_set_rejected` (with `details`) to the 422 row.
2. Add these rows at the end of the endpoint table:

```markdown
| POST | `/collections/{name}/eval-sets` | Upload an evaluation set (multipart `name`, `description`, `file` as JSONL or CSV) |
| GET | `/collections/{name}/eval-sets` | List sets with their latest run |
| GET | `/collections/{name}/eval-sets/{id}` | A set with its questions |
| DELETE | `/collections/{name}/eval-sets/{id}` | Delete a set and its runs (409 while one runs) |
| POST | `/collections/{name}/eval-sets/{id}/runs` | Start a run (202); one run at a time per server |
| GET | `/collections/{name}/eval-sets/{id}/runs` | Runs of a set, newest first |
| GET | `/collections/{name}/eval-runs/{id}` | Run status, progress, snapshot and aggregates |
| GET | `/collections/{name}/eval-runs/{id}/results` | Per-question results; `sort=<metric>` (weakest first), `filter=errors` |
| POST | `/collections/{name}/eval-runs/{id}/cancel` | Stop a run after the current question |
| DELETE | `/collections/{name}/eval-runs/{id}` | Delete a finished run |
| GET | `/collections/{name}/eval-runs/compare?base=&candidate=` | Compare two finished runs of one set; optional `metric` |
```

3. Replace the sentence "There is no evaluation endpoint yet; run evaluations with `rag-engine benchmark run`." with:

```markdown
Evaluation sets and runs are described in [the evaluation guide](../guides/evaluation.md#evaluating-a-live-collection).
`rag-engine benchmark run` remains the tool for comparing methods on public datasets.
```

4. Append to the Examples code block:

```bash
curl -s -X POST localhost:8000/api/v1/collections/handbook/eval-sets \
  -F name=smoke -F file=@questions.jsonl

curl -s -X POST localhost:8000/api/v1/collections/handbook/eval-sets/<set-id>/runs \
  -H 'Content-Type: application/json' -d '{"mode": "hybrid", "k_values": [1, 5, 10]}'

curl -s 'localhost:8000/api/v1/collections/handbook/eval-runs/compare?base=<run-a>&candidate=<run-b>'
```

- [ ] **Step 2: Evaluation guide**

Append to `docs/guides/evaluation.md`:

````markdown
## Evaluating a live collection

Benchmarks compare methods on public datasets with throwaway indexes. To check your own
collection, store an evaluation set on it and run the set through the API (or the console).

A set is a JSONL or CSV file of questions with the documents that should come back, judged by
`source_key` (the uploaded file name), so judgments survive re-ingestion:

```jsonl
{"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"], "answers": ["the peer reset the connection"]}
{"question": "Which timeout applies to uploads?", "relevant": {"limits.md": 2, "faq.md": 1}}
{"question": "What is the office wifi password?", "answerable": false}
```

CSV uses the columns `id,question,relevant,answers,answerable`; `relevant` separates keys with
`;` and takes an optional grade (`errors.md:2;faq.md`), `answers` separates references with `|`.
Sets are limited to `evaluation.max_set_items` questions (default 1,000) and are immutable;
upload a new set to change one. An upload is rejected with every problem and its line number.
Documents named in a set but missing from the collection are reported at upload and still count
as relevant, so a deleted document shows up as lower recall.

A run evaluates the set with one configuration: `mode`, `rerank`, `candidate_k`, `filters` and
`k_values` (default `[1, 5, 10]`), and with `"answers": true` also `top_k`, `budget_tokens`,
`temperature` and `max_tokens`. Retrieval metrics are the document-level metrics above, computed
from a separate retrieval of `3 × max(k)` chunks; answer metrics are those of the benchmark runner.
Each run records a snapshot (collection revision, document and chunk counts, models, version),
its aggregates and every question's result. Runs execute one at a time in the background; a
failing question is recorded and the run continues; Cancel keeps the results so far; a server
restart marks an unfinished run `interrupted`.

Comparing two runs of a set lists metric differences, snapshot and parameter changes, and the
questions that regressed, improved or stayed the same on one metric (nDCG at the largest shared
k, or `contains_answer` when both runs scored answers). Runs with answers call the configured
generation model once per question; with a paid API that costs money.
````

- [ ] **Step 3: Configuration, README, CHANGELOG**

1. `docs/guides/configuration.md`: after the `api` rows of the reference table, add:

```markdown
| **evaluation** | | |
| `max_set_items` | 1000 | Most questions one evaluation set may hold |
```

2. `README.md`, section REST API: change the endpoint sentence to "Endpoints live under `/api/v1`: `health`, `collections`, `collections/{name}/documents`, `collections/{name}/eval-sets` and `eval-runs` (evaluation), `ingestion`, `retrieval`, `query` (JSON or server-sent events), `models` and `metrics`."

3. `CHANGELOG.md`, under `## [Unreleased]` → `### Added`:

```markdown
- Live evaluation API: evaluation sets stored per collection (JSONL or CSV, questions with
  documents judged by source key, optional reference answers and unanswerable questions), runs
  against the live collection as background jobs with retrieval metrics and optional answer
  metrics, an environment snapshot per run, per-question results, Cancel, recovery of runs
  interrupted by a restart, and comparison of two runs question by question.
```

Under `### Changed`:

```markdown
- Benchmark per-query answer records also carry `answerable`, token counts and generation
  latency; answer scoring is shared with live evaluation. Aggregate results are unchanged.
```

- [ ] **Step 4: Bring the spec in line**

In `docs/superpowers/specs/2026-12-01-live-evaluation-design.md`:

1. In the Components table, add the row ``| `evaluation/aggregate.py` (new) | aggregates computed from stored per-question results, shared by finished, cancelled and interrupted runs |``.
2. Replace "Moving answer scoring to `evaluation/answers.py` must leave benchmark output identical; the existing runner tests guard that." with "Moving answer scoring to `evaluation/answers.py` leaves benchmark aggregates unchanged; per-query answer records gain `answerable`, token counts and generation latency so a summary can be recomputed from stored records."

- [ ] **Step 5: Final verification**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
uv run pytest -q
npm --prefix web run lint && npm --prefix web run typecheck && npm --prefix web test
```

Expected: every command succeeds (the web console is unchanged by this plan; its checks confirm nothing broke in the shared API types).

- [ ] **Step 6: Commit**

```bash
git add docs README.md CHANGELOG.md
git commit -m "Document live evaluation"
```

---

## After this plan

Plan 2 builds the console screens on these endpoints (sets, run, results, comparison, the Playground link from a result) and the end-to-end test. Write it after this plan is merged.
