# Live Evaluation Console Implementation Plan (plan 2 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the console's Evaluation screens (sets, one set with its run form and runs, one run with metrics and per-question results, and a comparison of two runs), let the Playground open from a result with the same question and parameters, and cover the flow end to end.

**Architecture:** Pure helpers in `web/src/lib/evaluation.ts` hold every rule that can be tested without a DOM: labels, number formatting, the direction of a change, k-value parsing, request bodies, revision markers and Playground links. `web/src/api/evaluation.ts` wraps the plan 1 endpoints in TanStack Query hooks that poll while a run is queued or running. Four pages in `web/src/pages/` compose small components from `web/src/evaluation/`. One backend task first removes two inefficiencies the console would hit on every visit (one query per set for its latest run, and loading every result to return one page).

**Tech Stack:** React 19, React Router 8, TanStack Query 5, Vitest, Testing Library, axe-core, Playwright 1.65; FastAPI and SQLite for the backend task.

**Spec:** `docs/superpowers/specs/2026-12-01-live-evaluation-design.md` (Console, Error handling, Testing 2 and 3). Visual system, voice and accessibility rules: `docs/superpowers/specs/2026-12-01-web-console-design.md`.

---

## Conventions for every task

- Work on the feature branch `evaluation-console`, not on `main`. Commit plans and code on the branch.
- Run npm commands from `web/`. LF line endings. Commits use the configured git identity, a short imperative subject, no co-author or tool trailers.
- A frontend task is done when `npm run lint && npm run typecheck && npm test` pass. The backend task is done when `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q` pass. On a Windows checkout without `uv` on PATH, use `.venv/Scripts/python -m pytest`, `.venv/Scripts/ruff` and `.venv/Scripts/mypy`.
- Copy follows the console's voice: sentence case, verb-first buttons, errors say what happened and what to do. A change is never shown by colour alone: it carries a sign and a word.
- Page tests mock the API with `mockApi`. The shell requests `GET /collections` on every page, so every page test mocks it. Unmatched requests answer 418, which the query client does not retry.
- `formatDateTime` uses the local time zone, so tests never assert on formatted dates; they find rows by status, question or other stable text.
- In `userEvent.type`, a literal `[` or `{` must be typed as `[[` or `{{`. Use `userEvent.clear` followed by `userEvent.type`, or `fireEvent.change`, for JSON text.
- The global `.hint` rule has `flex-basis: 100%`; inside flex rows use the new `.muted` class instead.

## API facts this plan relies on

All paths are under `/api/v1/collections/{name}`.

- `GET /eval-sets?limit=&offset=` returns a page (`items`, `limit`, `offset`, `next_offset`) of set summaries: `id`, `collection`, `name`, `description`, `item_count`, `created_at`, `latest_run` (a run or null), newest first. `limit` is at most 500.
- `POST /eval-sets` is multipart: `name` (1–100 characters), optional `description` (at most 1,000), `file`. It returns 201 with the summary plus `missing_documents: [{source_key, item_ids}]`. A used name is 409 `conflict`. An invalid file is 422 `eval_set_rejected` with `details: [{line: number | null, message}]`.
- `GET /eval-sets/{id}` adds `items: [{id, question, relevant: {source_key: grade}, answers: string[], answerable}]`. `DELETE /eval-sets/{id}` is 204, or 409 `conflict` while one of its runs is queued or running.
- `POST /eval-sets/{id}/runs` takes JSON: optional `mode` (`hybrid` | `dense` | `sparse`), `rerank`, `candidate_k` (1–1000), `filters`, `k_values` (1–6 distinct integers from 1 to 100, default `[1, 5, 10]`), `answers` (default false), and only with `answers`: `top_k` (1–200), `budget_tokens` (64–200,000), `temperature` (0–2), `max_tokens` (1–32,768). It returns 202 with the run. Another run queued or running anywhere on the server is 409 `evaluation_busy`; `answers` without a generation model is 503 `configuration_error`; a body that fails validation is 422 `invalid_request`.
- A run: `id`, `set_id`, `collection`, `status` (`queued`, `running`, `completed`, `failed`, `cancelled`, `interrupted`), `params` (every parameter above, `null` where the server default applies, `k_values` sorted), `snapshot` (null until it starts; then `collection_revision`, `documents`, `chunks`, `embedding: {provider, model}`, `reranker` (string or null), `generation` (`{provider, model}` or null), `rag_engine`), `total`, `processed`, `errors`, `aggregates` (null until it ends), `error` (`{code, message}` or null), `created_at`, `started_at`, `finished_at`.
- `aggregates`: `questions`, `judged`, `errors`, `partial`, `retrieval` (`{"ndcg@10": 0.6934, ...}` for `recall`, `precision`, `mrr`, `ndcg`, `hit_rate` at each k, rounded to 4 decimals), `latency` (`{"retrieval_total": {mean_ms, p50_ms, p95_ms, max_ms}, "<stage>": {...}}`, an empty object when there were no values), and for answer runs `answers`: `answers`, `answerable`, `unanswerable`, `scored_answers`, `exact_match`, `token_f1`, `contains_answer`, `contains_answer_when_answered`, `citation_validity`, `mean_citation_lexical_support`, `low_support_citation_rate`, `unsupported_rate`, `false_abstention_rate`, `correct_abstention_rate` (each a number or null), `mean_context_tokens`, `prompt_tokens`, `completion_tokens`, `generation_latency`.
- `GET /eval-sets/{id}/runs?limit=&offset=` returns a page of runs, newest first. `GET /eval-runs/{id}` returns one run. `POST /eval-runs/{id}/cancel` is 202 with the run, or 409 `conflict` if it ended.
- `GET /eval-runs/{id}/results?limit=&offset=&sort=&filter=` returns `items`, `limit`, `offset`, `next_offset`, `total`; `limit` is at most 200. `sort` is `position` or a per-question metric such as `ndcg@10` (ascending, errors last); a metric the run did not compute is 400 `invalid_input`. `filter=errors` keeps failed questions. A result is either `{position, item_id, error: {code, message}}` or `{position, item_id, ranked_documents: [{source_key, document_id, title, score, score_kind}], metrics: {"ndcg@10": ...} | null, first_relevant_rank, retrieval_latency_ms, stage_latency_ms, missing_documents: string[], answer?}`. `answer` holds `status` (`answered` | `unsupported` | `abstained`), `text`, `answerable`, `valid_citations`, `invalid_citations`, `context_tokens`, `citation_lexical_support`, `prompt_tokens`, `completion_tokens`, `generation_latency_ms`, optional `exact_match`, `token_f1`, `contains_answer`, and `citations: [{marker, source_key, chunk_id, lexical_support}]`.
- `GET /eval-runs/compare?base=&candidate=&metric=` returns `base`, `candidate`, `set_id`, `metric`, `metrics: [{name, base, candidate, difference, higher_is_better}]` (names: retrieval metrics, answer metrics, `retrieval_latency_p50_ms`, `retrieval_latency_p95_ms`), `snapshot_changes` and `parameter_changes` (`[{field, base, candidate}]`, nested fields flattened with dots, such as `embedding.model` or `filters.team`), `questions: {regressed, improved, unchanged: [{position, item_id, question, base, candidate, difference}], errors: [{position, item_id, question, base_error, candidate_error}]}`, `unscored`, `skipped`, `partial: {base, candidate}`. Runs of different sets, an unfinished run or an unknown metric are 400 `invalid_input`. A question counts as unchanged when its rounded difference is below 0.001.
- `GET /api/v1/models` returns `generation: {provider, model, remote} | null`.

## File structure

| File | Responsibility |
|---|---|
| `src/rag_engine/storage/sqlite.py` (modify) | latest run per set in one query; paged results and their count |
| `src/rag_engine/evaluation/live.py` (modify) | `list_sets` uses the one query; `results_page` pages in SQL when it can |
| `src/rag_engine/api/evaluation.py`, `src/rag_engine/api/schemas.py` (modify) | the results endpoint uses `results_page`; run `status` is a `Literal` in OpenAPI |
| `web/src/api/types.ts` (modify) | evaluation types |
| `web/src/lib/evaluation.ts` (create) | labels, formatting, statuses, parsing, request bodies, links, revision markers |
| `web/src/lib/playgroundParams.ts` (modify) | read and write the Playground's URL parameters |
| `web/src/pages/PlaygroundPage.tsx` (modify) | start the query bar from URL parameters |
| `web/src/api/evaluation.ts` (create) | query keys, queries with polling, mutations |
| `web/src/evaluation/evaluation.css` (create) | evaluation styles |
| `web/src/evaluation/NeedCollection.tsx` (create) | the "choose a collection" state of the four pages |
| `web/src/evaluation/SetExamples.tsx` (create) | JSONL and CSV examples |
| `web/src/evaluation/UploadSetForm.tsx` (create) | upload with missing-document warnings and line-numbered problems |
| `web/src/evaluation/RunStartError.tsx` (create) | busy server, missing generation model, other errors |
| `web/src/evaluation/RunsTable.tsx` (create) | runs with progress, Cancel, Run again, revision marker, Compare |
| `web/src/evaluation/QuestionsSection.tsx` (create) | the set's questions, collapsed |
| `web/src/evaluation/RunForm.tsx` (create) | run parameters and Evaluate answers |
| `web/src/evaluation/RunSummary.tsx` (create) | status explanation, metric × k table, latency, answer metrics, snapshot |
| `web/src/evaluation/ResultsSection.tsx` (create) | per-question table, failed filter, pager |
| `web/src/evaluation/QuestionDetail.tsx` (create) | ranked documents, missing documents, answer, Open in Playground |
| `web/src/evaluation/CompareSections.tsx` (create) | metric changes, snapshot and parameter changes, question groups |
| `web/src/pages/EvaluationSetsPage.tsx`, `EvalSetPage.tsx`, `EvalRunPage.tsx`, `EvalComparePage.tsx` (create) | the four screens |
| `web/src/routes.tsx`, `web/src/components/AppShell.tsx` (modify) | routes and the Evaluation navigation item |
| `web/src/test/evalFixtures.ts` (create) | sets, runs, results and a comparison |
| `web/e2e/evaluation.spec.ts` (create) | end-to-end flow |
| `README.md`, `CHANGELOG.md`, `docs/guides/evaluation.md`, the spec (modify) | docs |

---

### Task 1: Backend: latest runs in one query, results paged in SQL

The Sets screen calls `GET /eval-sets` on every visit, which runs one query per set for its latest run. The results endpoint loads every result of a run to return 50. This task fixes both without changing any response.

**Files:**
- Modify: `src/rag_engine/storage/sqlite.py`, `src/rag_engine/evaluation/live.py`, `src/rag_engine/api/evaluation.py`, `src/rag_engine/api/schemas.py`
- Test: `tests/unit/test_eval_storage.py`, `tests/integration/test_evaluation_api.py`

- [ ] **Step 1: Write the failing storage tests**

Append to `tests/unit/test_eval_storage.py`:

```python
def test_latest_run_of_each_set_in_one_query(store: SQLiteStore) -> None:
    for n in range(2):
        store.create_eval_set(eval_set(f"s{n}", f"set{n}"))
    for run_id in ("r0", "r1"):  # equal timestamps: the later insert is the newer run
        store.create_eval_run(run(run_id, "s0"))
        store.finish_eval_run(run_id, "completed", {}, None, NOW)
    latest = store.latest_eval_runs(["s0", "s1"])
    assert list(latest) == ["s0"] and latest["s0"]["id"] == "r1"
    assert latest["s0"]["status"] == "completed" and "newest" not in latest["s0"]
    assert store.latest_eval_runs([]) == {}


def test_results_are_paged_in_set_order(store: SQLiteStore) -> None:
    store.create_eval_set(eval_set())
    store.create_eval_run(run())
    store.start_eval_run("r1", {}, NOW)
    for position in range(3):
        store.add_eval_result("r1", position, f"q{position}", {"position": position}, errors=0)
    assert [r["position"] for r in store.list_eval_results("r1", 2, 1)] == [1, 2]
    assert [r["position"] for r in store.list_eval_results("r1", None, 1)] == [1, 2]
    assert [r["position"] for r in store.list_eval_results("r1")] == [0, 1, 2]
    assert store.count_eval_results("r1") == 3 and store.count_eval_results("none") == 0
```

- [ ] **Step 2: Write the failing API test**

Append to `tests/integration/test_evaluation_api.py`:

```python
def test_result_pages_report_the_total_and_sets_their_latest_run(tmp_path: Path) -> None:
    with serve(tmp_path) as (client, _):
        set_id = seed(client)
        run = start(client, set_id)
        url = f"{BASE}/eval-runs/{run['id']}/results"
        first = client.get(f"{url}?limit=1").json()
        assert [r["item_id"] for r in first["items"]] == ["reset"]
        assert first["total"] == 2 and first["next_offset"] == 1
        last = client.get(f"{url}?limit=1&offset=1").json()
        assert [r["item_id"] for r in last["items"]] == ["timeout"]
        assert last["next_offset"] is None
        by_metric = client.get(f"{url}?limit=1&sort=ndcg@1").json()
        assert by_metric["total"] == 2 and by_metric["next_offset"] == 1
        failed = client.get(f"{url}?filter=errors").json()
        assert failed["items"] == [] and failed["total"] == 0
        sets = client.get(f"{BASE}/eval-sets").json()["items"]
        assert sets[0]["latest_run"]["id"] == run["id"]
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/test_eval_storage.py tests/integration/test_evaluation_api.py -q`
Expected: FAIL with `AttributeError: 'SQLiteStore' object has no attribute 'latest_eval_runs'` (and `list_eval_results() takes 2 positional arguments`). The API test may already pass, because the responses do not change; it guards the refactor.

- [ ] **Step 4: Add the store methods**

In `src/rag_engine/storage/sqlite.py`, insert after `list_eval_runs`:

```python
    def latest_eval_runs(self, set_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """The newest run of each set that has one, keyed by set ID, in one query."""
        if not set_ids:
            return {}
        marks = ", ".join("?" for _ in set_ids)
        rows = self._query(
            "SELECT * FROM (SELECT eval_runs.*, ROW_NUMBER() OVER ("
            "PARTITION BY set_id ORDER BY created_at DESC, rowid DESC) AS newest "
            f"FROM eval_runs WHERE set_id IN ({marks})) "  # noqa: S608 - placeholders only
            "WHERE newest = 1",
            tuple(set_ids),
        )
        return {row["set_id"]: self._eval_run(row) for row in rows}
```

Replace `list_eval_results` with:

```python
    def list_eval_results(
        self, run_id: str, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Results in set order; ``limit=None`` returns every result from ``offset`` on."""
        rows = self._query(
            "SELECT result FROM eval_results WHERE run_id = ? "
            "ORDER BY position LIMIT ? OFFSET ?",
            (run_id, -1 if limit is None else limit, offset),
        )
        return [json.loads(row[0]) for row in rows]

    def count_eval_results(self, run_id: str) -> int:
        rows = self._query("SELECT COUNT(*) FROM eval_results WHERE run_id = ?", (run_id,))
        return int(rows[0][0])
```

`Sequence` is already imported from `collections.abc` in this module (it is used by `_query`); if it is not, add it to that import. `_eval_run` reads columns by name, so the extra `newest` column is ignored.

- [ ] **Step 5: Use them in the evaluator**

In `src/rag_engine/evaluation/live.py`, replace `list_sets` with:

```python
    def list_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        self.engine.require_collection(collection)
        sets = self._store.list_eval_sets(collection, limit, offset)
        latest = self._store.latest_eval_runs([eval_set["id"] for eval_set in sets])
        for eval_set in sets:
            eval_set["latest_run"] = latest.get(eval_set["id"])
        return sets
```

Insert after `results`:

```python
    def results_page(
        self,
        collection: str,
        run_id: str,
        *,
        limit: int,
        offset: int,
        sort: str = "position",
        errors_only: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of results and the number of results that match.

        Position order without a filter is paged in SQL; sorting by a metric or keeping only
        errors needs every result, so those go through :meth:`results`.
        """
        if sort == "position" and not errors_only:
            self.require_run(collection, run_id)
            page = self._store.list_eval_results(run_id, limit, offset)
            return page, self._store.count_eval_results(run_id)
        results = self.results(collection, run_id, sort=sort, errors_only=errors_only)
        return results[offset : offset + limit], len(results)
```

- [ ] **Step 6: Use `results_page` in the endpoint and type the status**

In `src/rag_engine/api/evaluation.py`, replace the body of `list_eval_results` after `who.require(name)` with:

```python
        items, total = evaluator.results_page(
            name,
            run_id,
            limit=limit,
            offset=offset,
            sort=sort,
            errors_only=filter_ == "errors",
        )
        end = offset + limit
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "next_offset": end if end < total else None,
            "total": total,
        }
```

In `src/rag_engine/api/schemas.py`, change `from typing import Any` to `from typing import Any, Literal`, and in `class EvalRun` replace `status: str` with:

```python
    status: Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
```

- [ ] **Step 7: Run the checks**

Run: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy && uv run pytest -q`
Expected: all pass, including the existing live-evaluation and API tests, whose responses did not change.

- [ ] **Step 8: Commit**

```bash
git add src/rag_engine/storage/sqlite.py src/rag_engine/evaluation/live.py src/rag_engine/api/evaluation.py src/rag_engine/api/schemas.py tests/unit/test_eval_storage.py tests/integration/test_evaluation_api.py
git commit -m "Fetch latest runs in one query and page results in SQL"
```

---

### Task 2: Evaluation types and pure helpers

**Files:**
- Modify: `web/src/api/types.ts`
- Create: `web/src/lib/evaluation.ts`, `web/src/lib/evaluation.test.ts`

- [ ] **Step 1: Add the types**

Append to `web/src/api/types.ts`:

```ts
export type EvalRunStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface EvalRunParams {
  mode: RetrievalModeValue | null;
  rerank: boolean | null;
  candidate_k: number | null;
  filters: MetadataFilter | null;
  k_values: number[];
  answers: boolean;
  top_k: number | null;
  budget_tokens: number | null;
  temperature: number | null;
  max_tokens: number | null;
}

export interface EvalSnapshot {
  collection_revision: number;
  documents: number;
  chunks: number;
  embedding: { provider: string; model: string };
  reranker: string | null;
  generation: { provider: string; model: string } | null;
  rag_engine: string;
}

export interface LatencySummary {
  mean_ms?: number;
  p50_ms?: number;
  p95_ms?: number;
  max_ms?: number;
}

export interface EvalAnswerSummary {
  answers: number;
  answerable: number;
  unanswerable: number;
  scored_answers: number;
  exact_match: number | null;
  token_f1: number | null;
  contains_answer: number | null;
  contains_answer_when_answered: number | null;
  citation_validity: number | null;
  mean_citation_lexical_support: number | null;
  low_support_citation_rate: number | null;
  unsupported_rate: number | null;
  false_abstention_rate: number | null;
  correct_abstention_rate: number | null;
  mean_context_tokens: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  generation_latency: LatencySummary;
}

export interface EvalAggregates {
  questions: number;
  judged: number;
  errors: number;
  partial: boolean;
  retrieval: Record<string, number>;
  latency: Record<string, LatencySummary>;
  answers?: EvalAnswerSummary;
}

export interface EvalError {
  code: string;
  message: string;
}

export interface EvalRun {
  id: string;
  set_id: string;
  collection: string;
  status: EvalRunStatus;
  params: EvalRunParams;
  snapshot: EvalSnapshot | null;
  total: number;
  processed: number;
  errors: number;
  aggregates: EvalAggregates | null;
  error: EvalError | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type EvalRunPage = Page<EvalRun>;

export interface EvalItem {
  id: string;
  question: string;
  relevant: Record<string, number>;
  answers: string[];
  answerable: boolean;
}

export interface EvalSetSummary {
  id: string;
  collection: string;
  name: string;
  description: string | null;
  item_count: number;
  created_at: string;
  latest_run: EvalRun | null;
}

export type EvalSetPage = Page<EvalSetSummary>;

export interface EvalSetDetail extends EvalSetSummary {
  items: EvalItem[];
}

export interface MissingDocument {
  source_key: string;
  item_ids: string[];
}

export interface EvalSetCreated extends EvalSetSummary {
  missing_documents: MissingDocument[];
}

export interface RankedDocument {
  source_key: string;
  document_id: string;
  title: string;
  score: number;
  score_kind: string;
}

export interface EvalCitation {
  marker: number;
  source_key: string | null;
  chunk_id: string;
  lexical_support: number | null;
}

export interface EvalAnswerRecord {
  status: AnswerStatus;
  text: string;
  answerable: boolean;
  valid_citations: number;
  invalid_citations: number;
  context_tokens: number;
  citation_lexical_support: number[];
  prompt_tokens: number;
  completion_tokens: number;
  generation_latency_ms: number | null;
  exact_match?: number;
  token_f1?: number;
  contains_answer?: number;
  citations: EvalCitation[];
}

export interface EvalResultOk {
  position: number;
  item_id: string;
  ranked_documents: RankedDocument[];
  metrics: Record<string, number> | null;
  first_relevant_rank: number | null;
  retrieval_latency_ms: number;
  stage_latency_ms: Record<string, number>;
  missing_documents: string[];
  answer?: EvalAnswerRecord;
}

export interface EvalResultError {
  position: number;
  item_id: string;
  error: EvalError;
}

export type EvalResult = EvalResultOk | EvalResultError;

export interface EvalResultPage extends Page<EvalResult> {
  total: number;
}

export interface MetricChange {
  name: string;
  base: number;
  candidate: number;
  difference: number;
  higher_is_better: boolean;
}

export interface FieldChange {
  field: string;
  base: unknown;
  candidate: unknown;
}

export interface ComparedQuestion {
  position: number;
  item_id: string;
  question: string;
  base: number;
  candidate: number;
  difference: number;
}

export interface ErroredQuestion {
  position: number;
  item_id: string;
  question: string;
  base_error: EvalError | null;
  candidate_error: EvalError | null;
}

export interface EvalComparison {
  base: string;
  candidate: string;
  set_id: string;
  metric: string;
  metrics: MetricChange[];
  snapshot_changes: FieldChange[];
  parameter_changes: FieldChange[];
  questions: {
    regressed: ComparedQuestion[];
    improved: ComparedQuestion[];
    unchanged: ComparedQuestion[];
    errors: ErroredQuestion[];
  };
  unscored: number;
  skipped: number;
  partial: { base: boolean; candidate: boolean };
}
```

- [ ] **Step 2: Write the failing tests**

Create `web/src/lib/evaluation.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test } from "vitest";
import type { EvalRun, EvalRunParams } from "../api/types";
import {
  compareOrder,
  direction,
  evalLink,
  fieldLabel,
  formatDelta,
  formatField,
  formatRelevant,
  formatScore,
  headlineMetric,
  headlineValue,
  isActive,
  isErrorResult,
  metricLabel,
  optionalNumber,
  paramSummary,
  parseKValues,
  playgroundParamsFor,
  plural,
  revisionChanges,
  runStatusText,
  sharedQuestionMetrics,
  toRunBody,
} from "./evaluation";

const PARAMS: EvalRunParams = {
  mode: null,
  rerank: null,
  candidate_k: null,
  filters: null,
  k_values: [1, 5, 10],
  answers: false,
  top_k: null,
  budget_tokens: null,
  temperature: null,
  max_tokens: null,
};

function run(overrides: Partial<EvalRun> = {}): EvalRun {
  return {
    id: "r1",
    set_id: "s1",
    collection: "handbook",
    status: "completed",
    params: PARAMS,
    snapshot: null,
    total: 3,
    processed: 3,
    errors: 0,
    aggregates: null,
    error: null,
    created_at: "2026-12-01T10:00:00Z",
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function snapshot(revision: number) {
  return {
    collection_revision: revision,
    documents: 1,
    chunks: 1,
    embedding: { provider: "hash", model: "h" },
    reranker: null,
    generation: null,
    rag_engine: "0.1.0",
  };
}

describe("statuses", () => {
  test("queued and running are active", () => {
    expect(isActive("queued")).toBe(true);
    expect(isActive("running")).toBe(true);
    expect(isActive("interrupted")).toBe(false);
  });

  test("describe progress", () => {
    expect(runStatusText(run({ status: "running", processed: 1 }))).toBe(
      "Running: 1 of 3 questions",
    );
    expect(runStatusText(run())).toBe("Completed: 3 questions");
    expect(runStatusText(run({ status: "cancelled", processed: 2 }))).toBe(
      "Cancelled after 2 of 3 questions",
    );
    expect(runStatusText(run({ status: "interrupted", processed: 0 }))).toBe(
      "Interrupted after 0 of 3 questions",
    );
    expect(runStatusText(run({ status: "queued", processed: 0 }))).toBe("Queued");
  });

  test("plural", () => {
    expect(plural(1, "question")).toBe("1 question");
    expect(plural(2, "question")).toBe("2 questions");
    expect(plural(1200, "question")).toBe("1,200 questions");
  });
});

describe("metrics", () => {
  test("labels", () => {
    expect(metricLabel("ndcg@10")).toBe("nDCG@10");
    expect(metricLabel("hit_rate@1")).toBe("Hit rate@1");
    expect(metricLabel("contains_answer")).toBe("Contains answer");
    expect(metricLabel("retrieval_latency_p95_ms")).toBe("Retrieval latency p95");
    expect(metricLabel("something_new")).toBe("something_new");
  });

  test("scores keep three decimals and show a dash when missing", () => {
    expect(formatScore(0.69344)).toBe("0.693");
    expect(formatScore(1)).toBe("1.000");
    expect(formatScore(null)).toBe("–");
    expect(formatScore(undefined)).toBe("–");
  });

  test("the headline is nDCG at the largest k", () => {
    expect(headlineMetric(PARAMS)).toBe("ndcg@10");
    const finished = run({
      aggregates: {
        questions: 3,
        judged: 2,
        errors: 0,
        partial: false,
        retrieval: { "ndcg@10": 0.5 },
        latency: {},
      },
    });
    expect(headlineValue(finished)).toBe(0.5);
    expect(headlineValue(run())).toBeNull();
  });

  test("a change's direction depends on which way is better", () => {
    expect(direction(0.05, true)).toBe("better");
    expect(direction(-0.05, true)).toBe("worse");
    expect(direction(-2, false)).toBe("better");
    expect(direction(0.0004, true)).toBe("unchanged");
    expect(direction(0, false)).toBe("unchanged");
    expect(direction(0.0004, false, true)).toBe("better");
  });

  test("changes carry a sign", () => {
    expect(formatDelta(0.05)).toBe("+0.050");
    expect(formatDelta(-0.1934)).toBe("−0.193");
    expect(formatDelta(0)).toBe("0.000");
    expect(formatDelta(-2.1, true)).toBe("−2.1 ms");
  });

  test("shared question metrics", () => {
    const other = { ...PARAMS, k_values: [5, 20] };
    expect(sharedQuestionMetrics(PARAMS, other)).toEqual([
      "ndcg@5",
      "recall@5",
      "precision@5",
      "mrr@5",
      "hit_rate@5",
    ]);
    const answers = { ...PARAMS, answers: true, k_values: [10] };
    expect(sharedQuestionMetrics(answers, answers)).toContain("contains_answer");
  });
});

describe("forms", () => {
  test("k values", () => {
    expect(parseKValues("10, 1 5")).toEqual({ values: [1, 5, 10], error: null });
    expect(parseKValues(" ").error).toBe("Enter at least one k, like 1, 5, 10.");
    expect(parseKValues("0, 5").error).toBe("Each k must be a whole number from 1 to 100.");
    expect(parseKValues("2.5").error).toBe("Each k must be a whole number from 1 to 100.");
    expect(parseKValues("5, 5").error).toBe("List each k once.");
    expect(parseKValues("1,2,3,4,5,6,7").error).toBe("Use at most 6 values of k.");
  });

  test("optional numbers", () => {
    expect(optionalNumber("")).toBeNull();
    expect(optionalNumber(" 12 ")).toBe(12);
    expect(optionalNumber("abc")).toBeNull();
  });

  test("the run body leaves defaults to the server and drops answer options without answers", () => {
    const form = {
      mode: null,
      rerank: false,
      candidateK: 50,
      filters: null,
      kValues: [1, 3],
      answers: false,
      topK: 4,
      budgetTokens: null,
      temperature: null,
      maxTokens: null,
    };
    expect(toRunBody(form)).toEqual({ k_values: [1, 3], answers: false, rerank: false, candidate_k: 50 });
    expect(toRunBody({ ...form, answers: true, mode: "dense" })).toEqual({
      k_values: [1, 3],
      answers: true,
      mode: "dense",
      rerank: false,
      candidate_k: 50,
      top_k: 4,
    });
  });
});

describe("display", () => {
  test("parameter summary", () => {
    expect(paramSummary(PARAMS)).toBe("server mode · server rerank · k 1, 5, 10");
    expect(
      paramSummary({ ...PARAMS, mode: "sparse", rerank: false, candidate_k: 40, filters: { team: "net" }, answers: true }),
    ).toBe("sparse · no rerank · k 1, 5, 10 · 40 candidates · filtered · answers");
  });

  test("relevant documents", () => {
    expect(formatRelevant({ "a.md": 1, "b.md": 3 })).toBe("a.md, b.md (grade 3)");
    expect(formatRelevant({})).toBe("");
  });

  test("fields", () => {
    expect(fieldLabel("collection_revision")).toBe("Collection revision");
    expect(fieldLabel("embedding.model")).toBe("Embedding model");
    expect(fieldLabel("filters.team")).toBe("Filter team");
    expect(fieldLabel("unknown")).toBe("unknown");
    expect(formatField(null)).toBe("none");
    expect(formatField("sparse")).toBe("sparse");
    expect(formatField([1, 5])).toBe("[1,5]");
    expect(formatField(false)).toBe("false");
  });

  test("links keep the collection", () => {
    expect(evalLink("/evaluation/sets/s 1", "handbook")).toBe("/evaluation/sets/s 1?collection=handbook");
    expect(evalLink("/evaluation/compare", "handbook", { base: "a", candidate: "b" })).toBe(
      "/evaluation/compare?collection=handbook&base=a&candidate=b",
    );
  });
});

describe("runs", () => {
  test("marks runs whose collection revision differs from the previous run", () => {
    const runs = [
      run({ id: "r3", snapshot: snapshot(5) }),
      run({ id: "r2", snapshot: snapshot(4) }),
      run({ id: "r1", snapshot: snapshot(4) }),
      run({ id: "r0", snapshot: null }),
    ];
    expect([...revisionChanges(runs)]).toEqual(["r3"]);
  });

  test("the older run is the base", () => {
    const older = run({ id: "old", created_at: "2026-12-01T09:00:00Z" });
    const newer = run({ id: "new", created_at: "2026-12-01T10:00:00Z" });
    expect(compareOrder(newer, older)).toEqual({ base: older, candidate: newer });
  });

  test("error results", () => {
    expect(isErrorResult({ position: 0, item_id: "q", error: { code: "x", message: "y" } })).toBe(true);
  });

  test("playground parameters follow the run", () => {
    expect(playgroundParamsFor("Why?", "handbook", { ...PARAMS, candidate_k: 30 })).toEqual({
      kind: "retrieval",
      question: "Why?",
      collection: "handbook",
      mode: "hybrid",
      topK: 10,
      rerank: null,
      candidateK: 30,
      budgetTokens: null,
      temperature: null,
      filters: null,
    });
    const answers = { ...PARAMS, mode: "dense" as const, answers: true, top_k: 4, temperature: 0.2, candidate_k: 30 };
    expect(playgroundParamsFor("Why?", "handbook", answers)).toMatchObject({
      kind: "answer",
      mode: "dense",
      topK: 4,
      candidateK: null,
      temperature: 0.2,
    });
  });
});
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `npx vitest run src/lib/evaluation.test.ts`
Expected: FAIL, `Failed to resolve import "./evaluation"`.

- [ ] **Step 4: Write the helpers**

Create `web/src/lib/evaluation.ts`:

```ts
/** Rules for the evaluation screens that need no DOM: labels, formatting, parsing, links. */
import type {
  EvalResult,
  EvalResultError,
  EvalRun,
  EvalRunParams,
  EvalRunStatus,
  MetadataFilter,
  RetrievalModeValue,
} from "../api/types";
import type { Tone } from "../components/StatusBadge";
import { formatCount, formatMs } from "./format";
import type { PlaygroundParams } from "./playgroundParams";

export function isActive(status: EvalRunStatus): boolean {
  return status === "queued" || status === "running";
}

export const STATUS_LABELS: Record<EvalRunStatus, string> = {
  queued: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

export const STATUS_TONES: Record<EvalRunStatus, Tone> = {
  queued: "neutral",
  running: "neutral",
  completed: "success",
  failed: "danger",
  cancelled: "warning",
  interrupted: "warning",
};

export function plural(count: number, word: string): string {
  return `${formatCount(count)} ${count === 1 ? word : `${word}s`}`;
}

export function runStatusText(run: EvalRun): string {
  const progress = `${run.processed} of ${plural(run.total, "question")}`;
  switch (run.status) {
    case "queued":
      return "Queued";
    case "running":
      return `Running: ${progress}`;
    case "completed":
      return `Completed: ${plural(run.processed, "question")}`;
    case "cancelled":
      return `Cancelled after ${progress}`;
    case "interrupted":
      return `Interrupted after ${progress}`;
    case "failed":
      return `Failed after ${progress}`;
  }
}

/** Per-question retrieval metrics, in the order the tables show them. */
export const RETRIEVAL_METRICS = ["ndcg", "recall", "precision", "mrr", "hit_rate"] as const;

export const RETRIEVAL_LABELS: Record<(typeof RETRIEVAL_METRICS)[number], string> = {
  ndcg: "nDCG",
  recall: "Recall",
  precision: "Precision",
  mrr: "MRR",
  hit_rate: "Hit rate",
};

/** Aggregate answer metrics, in the order the run page shows them. */
export const ANSWER_METRICS = [
  "contains_answer",
  "contains_answer_when_answered",
  "exact_match",
  "token_f1",
  "citation_validity",
  "mean_citation_lexical_support",
  "low_support_citation_rate",
  "unsupported_rate",
  "false_abstention_rate",
  "correct_abstention_rate",
] as const;

const OTHER_LABELS: Record<string, string> = {
  exact_match: "Exact match",
  token_f1: "Token F1",
  contains_answer: "Contains answer",
  contains_answer_when_answered: "Contains answer, when answered",
  citation_validity: "Citation validity",
  mean_citation_lexical_support: "Mean citation support",
  low_support_citation_rate: "Low-support citation rate",
  unsupported_rate: "Unsupported rate",
  false_abstention_rate: "False abstention rate",
  correct_abstention_rate: "Correct abstention rate",
  retrieval_latency_p50_ms: "Retrieval latency p50",
  retrieval_latency_p95_ms: "Retrieval latency p95",
};

export function metricLabel(name: string): string {
  const match = /^([a-z_]+)@(\d+)$/.exec(name);
  const base = match?.[1] as (typeof RETRIEVAL_METRICS)[number] | undefined;
  if (match && base && base in RETRIEVAL_LABELS) {
    return `${RETRIEVAL_LABELS[base]}@${match[2]}`;
  }
  return OTHER_LABELS[name] ?? name;
}

export function isLatencyMetric(name: string): boolean {
  return name.endsWith("_ms");
}

export function formatScore(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : value.toFixed(3);
}

/** Below this a score change counts as unchanged, as the server classifies questions. */
export const UNCHANGED_BELOW = 0.001;

export type Direction = "better" | "worse" | "unchanged";

export function direction(difference: number, higherIsBetter: boolean, latency = false): Direction {
  if (difference === 0 || (!latency && Math.abs(difference) < UNCHANGED_BELOW)) {
    return "unchanged";
  }
  return (difference > 0) === higherIsBetter ? "better" : "worse";
}

export const DIRECTION_TEXT: Record<Direction, string> = {
  better: "better",
  worse: "worse",
  unchanged: "no change",
};

/** A signed change; the minus is U+2212 so it reads as a sign, not a hyphen. */
export function formatDelta(difference: number, latency = false): string {
  const sign = difference > 0 ? "+" : difference < 0 ? "−" : "";
  const size = Math.abs(difference);
  return `${sign}${latency ? formatMs(size) : size.toFixed(3)}`;
}

export function maxK(params: EvalRunParams): number {
  return Math.max(...params.k_values);
}

export function headlineMetric(params: EvalRunParams): string {
  return `ndcg@${maxK(params)}`;
}

export function headlineValue(run: EvalRun): number | null {
  return run.aggregates?.retrieval[headlineMetric(run.params)] ?? null;
}

/** The per-question metrics both runs can be compared on (the server may still lack some). */
export function sharedQuestionMetrics(a: EvalRunParams, b: EvalRunParams): string[] {
  const shared = a.k_values.filter((k) => b.k_values.includes(k));
  const names = shared.flatMap((k) => RETRIEVAL_METRICS.map((m) => `${m}@${k}`));
  if (a.answers && b.answers) {
    names.push("contains_answer", "token_f1", "exact_match");
  }
  return names;
}

export function parseKValues(text: string): { values: number[] | null; error: string | null } {
  const parts = text.split(/[\s,]+/).filter(Boolean);
  if (parts.length === 0) {
    return { values: null, error: "Enter at least one k, like 1, 5, 10." };
  }
  const values = parts.map(Number);
  if (values.some((k) => !Number.isInteger(k) || k < 1 || k > 100)) {
    return { values: null, error: "Each k must be a whole number from 1 to 100." };
  }
  if (new Set(values).size !== values.length) {
    return { values: null, error: "List each k once." };
  }
  if (values.length > 6) {
    return { values: null, error: "Use at most 6 values of k." };
  }
  return { values: [...values].sort((x, y) => x - y), error: null };
}

export function optionalNumber(text: string): number | null {
  const value = Number(text);
  return text.trim() === "" || Number.isNaN(value) ? null : value;
}

/** What the run form collects. `null` leaves an option to the server's configuration. */
export interface RunFormValues {
  mode: RetrievalModeValue | null;
  rerank: boolean | null;
  candidateK: number | null;
  filters: MetadataFilter | null;
  kValues: number[];
  answers: boolean;
  topK: number | null;
  budgetTokens: number | null;
  temperature: number | null;
  maxTokens: number | null;
}

export function toRunBody(form: RunFormValues): Record<string, unknown> {
  const optional: Record<string, unknown> = {
    mode: form.mode,
    rerank: form.rerank,
    candidate_k: form.candidateK,
    filters: form.filters,
  };
  if (form.answers) {
    Object.assign(optional, {
      top_k: form.topK,
      budget_tokens: form.budgetTokens,
      temperature: form.temperature,
      max_tokens: form.maxTokens,
    });
  }
  const body: Record<string, unknown> = { k_values: form.kValues, answers: form.answers };
  for (const [key, value] of Object.entries(optional)) {
    if (value !== null) {
      body[key] = value;
    }
  }
  return body;
}

export function paramSummary(params: EvalRunParams): string {
  const parts = [
    params.mode ?? "server mode",
    params.rerank === null ? "server rerank" : params.rerank ? "rerank" : "no rerank",
    `k ${params.k_values.join(", ")}`,
  ];
  if (params.candidate_k !== null) {
    parts.push(`${params.candidate_k} candidates`);
  }
  if (params.filters) {
    parts.push("filtered");
  }
  if (params.answers) {
    parts.push("answers");
  }
  return parts.join(" · ");
}

export function formatRelevant(relevant: Record<string, number>): string {
  return Object.entries(relevant)
    .map(([key, grade]) => (grade === 1 ? key : `${key} (grade ${grade})`))
    .join(", ");
}

const FIELD_LABELS: Record<string, string> = {
  collection_revision: "Collection revision",
  documents: "Documents",
  chunks: "Chunks",
  "embedding.provider": "Embedding provider",
  "embedding.model": "Embedding model",
  reranker: "Reranker",
  generation: "Generation model",
  "generation.provider": "Generation provider",
  "generation.model": "Generation model",
  rag_engine: "rag-engine version",
  mode: "Retrieval mode",
  rerank: "Rerank",
  candidate_k: "Candidates per retriever",
  filters: "Metadata filters",
  k_values: "Cut-offs (k)",
  answers: "Evaluate answers",
  top_k: "Chunks for the answer",
  budget_tokens: "Context budget (tokens)",
  temperature: "Temperature",
  max_tokens: "Answer token limit",
};

export function fieldLabel(field: string): string {
  if (field.startsWith("filters.")) {
    return `Filter ${field.slice("filters.".length)}`;
  }
  return FIELD_LABELS[field] ?? field;
}

export function formatField(value: unknown): string {
  if (value === null || value === undefined) {
    return "none";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** An evaluation path that keeps the active collection (and any extra parameters) in the URL. */
export function evalLink(path: string, collection: string, extra: Record<string, string> = {}): string {
  return `${path}?${new URLSearchParams({ collection, ...extra }).toString()}`;
}

/** Runs are newest first; a run is marked when its collection revision differs from the next. */
export function revisionChanges(runs: EvalRun[]): Set<string> {
  const changed = new Set<string>();
  runs.forEach((run, i) => {
    const now = run.snapshot?.collection_revision;
    const before = runs[i + 1]?.snapshot?.collection_revision;
    if (now !== undefined && before !== undefined && now !== before) {
      changed.add(run.id);
    }
  });
  return changed;
}

/** The earlier run is the base, so a comparison reads as "what changed since". */
export function compareOrder(a: EvalRun, b: EvalRun): { base: EvalRun; candidate: EvalRun } {
  return a.created_at <= b.created_at ? { base: a, candidate: b } : { base: b, candidate: a };
}

export function isErrorResult(result: EvalResult): result is EvalResultError {
  return "error" in result;
}

/**
 * The Playground query matching a run's configuration. A retrieval run shows max(k) chunks;
 * the Playground has no "server default" mode, so a run on the server's mode opens as hybrid.
 */
export function playgroundParamsFor(
  question: string,
  collection: string,
  params: EvalRunParams,
): PlaygroundParams {
  return {
    kind: params.answers ? "answer" : "retrieval",
    question,
    collection,
    mode: params.mode ?? "hybrid",
    topK: params.answers ? params.top_k : maxK(params),
    rerank: params.rerank,
    candidateK: params.answers ? null : params.candidate_k,
    budgetTokens: params.answers ? params.budget_tokens : null,
    temperature: params.answers ? params.temperature : null,
    filters: params.filters,
  };
}
```

- [ ] **Step 5: Run the tests**

Run: `npx vitest run src/lib/evaluation.test.ts`
Expected: PASS. Then run `npm run lint && npm run typecheck && npm test`; if Prettier-style line length is enforced by ESLint, wrap the long test lines it reports.

- [ ] **Step 6: Commit**

```bash
git add web/src/api/types.ts web/src/lib/evaluation.ts web/src/lib/evaluation.test.ts
git commit -m "Add evaluation types and display helpers to the console"
```

---

### Task 3: Playground reads its query from the URL

**Files:**
- Modify: `web/src/lib/playgroundParams.ts`, `web/src/lib/playgroundParams.test.ts`, `web/src/pages/PlaygroundPage.tsx`, `web/src/pages/PlaygroundPage.test.tsx`

- [ ] **Step 1: Write the failing unit tests**

Append to `web/src/lib/playgroundParams.test.ts` (add `paramsFromSearch` and `playgroundSearch` to its import from `./playgroundParams`):

```ts
describe("URL parameters", () => {
  test("read a linked query", () => {
    const search = new URLSearchParams(
      "question=Why%3F&kind=retrieval&mode=sparse&top_k=10&rerank=false&candidate_k=30&budget_tokens=500&filters=%7B%22team%22%3A%22net%22%7D",
    );
    expect(paramsFromSearch(search, "handbook")).toEqual({
      kind: "retrieval",
      question: "Why?",
      collection: "handbook",
      mode: "sparse",
      topK: 10,
      rerank: false,
      candidateK: 30,
      budgetTokens: null,
      temperature: null,
      filters: { team: "net" },
    });
  });

  test("ignore values out of range and fall back to defaults", () => {
    const search = new URLSearchParams(
      "question=Why&kind=bogus&mode=fuzzy&top_k=0&rerank=maybe&temperature=3&budget_tokens=64&filters=nope",
    );
    expect(paramsFromSearch(search, "handbook")).toEqual({
      kind: "answer",
      question: "Why",
      collection: "handbook",
      mode: "hybrid",
      topK: null,
      rerank: null,
      candidateK: null,
      budgetTokens: 64,
      temperature: null,
      filters: null,
    });
  });

  test("no question means no linked query", () => {
    expect(paramsFromSearch(new URLSearchParams("question=%20&kind=answer"), "handbook")).toBeNull();
  });

  test("write and read back", () => {
    const params = {
      kind: "answer" as const,
      question: "What does ECONNRESET mean?",
      collection: "handbook",
      mode: "dense" as const,
      topK: 4,
      rerank: true,
      candidateK: null,
      budgetTokens: 800,
      temperature: 0.2,
      filters: { team: "net" },
    };
    const search = playgroundSearch(params);
    expect(search.startsWith("?collection=handbook&question=What+does+ECONNRESET+mean%3F&kind=answer&mode=dense")).toBe(true);
    expect(paramsFromSearch(new URLSearchParams(search), "handbook")).toEqual(params);
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/lib/playgroundParams.test.ts`
Expected: FAIL, `paramsFromSearch` is not exported.

- [ ] **Step 3: Implement**

Append to `web/src/lib/playgroundParams.ts`:

```ts
const MODES: readonly RetrievalModeValue[] = ["hybrid", "dense", "sparse"];

function boundedNumber(text: string | null, min: number, max: number, integer = true): number | null {
  if (text === null || text.trim() === "") {
    return null;
  }
  const value = Number(text);
  if (!Number.isFinite(value) || value < min || value > max || (integer && !Number.isInteger(value))) {
    return null;
  }
  return value;
}

/**
 * Initial query bar values from a link, such as an evaluation result's "Open in Playground".
 * Null when the link has no question. Invalid values fall back to the defaults; nothing runs.
 */
export function paramsFromSearch(search: URLSearchParams, collection: string): PlaygroundParams | null {
  const question = search.get("question")?.trim();
  if (!question) {
    return null;
  }
  const kind: QueryKind = search.get("kind") === "retrieval" ? "retrieval" : "answer";
  const mode = search.get("mode") as RetrievalModeValue | null;
  const rerank = search.get("rerank");
  return {
    kind,
    question,
    collection,
    mode: mode !== null && MODES.includes(mode) ? mode : "hybrid",
    topK: boundedNumber(search.get("top_k"), 1, 200),
    rerank: rerank === "true" ? true : rerank === "false" ? false : null,
    candidateK: kind === "retrieval" ? boundedNumber(search.get("candidate_k"), 1, 1000) : null,
    budgetTokens: kind === "answer" ? boundedNumber(search.get("budget_tokens"), 64, 200000) : null,
    temperature: kind === "answer" ? boundedNumber(search.get("temperature"), 0, 2, false) : null,
    filters: parseFilters(search.get("filters") ?? "").filters,
  };
}

/** The `?…` part of a Playground link that opens with `p` in the query bar. */
export function playgroundSearch(p: PlaygroundParams): string {
  const search = new URLSearchParams({
    collection: p.collection,
    question: p.question,
    kind: p.kind,
    mode: p.mode,
  });
  const optional: Array<[string, number | boolean | null]> = [
    ["top_k", p.topK],
    ["rerank", p.rerank],
    ["candidate_k", p.candidateK],
    ["budget_tokens", p.budgetTokens],
    ["temperature", p.temperature],
  ];
  for (const [key, value] of optional) {
    if (value !== null) {
      search.set(key, String(value));
    }
  }
  if (p.filters) {
    search.set("filters", JSON.stringify(p.filters));
  }
  return `?${search.toString()}`;
}
```

- [ ] **Step 4: Run the unit tests**

Run: `npx vitest run src/lib/playgroundParams.test.ts`
Expected: PASS.

- [ ] **Step 5: Write the failing page test**

Add to the `describe("PlaygroundPage", ...)` block in `web/src/pages/PlaygroundPage.test.tsx`:

```ts
  test("starts from a linked query without running it", async () => {
    const { requests } = api();
    renderApp(
      "/playground?collection=handbook&question=What+does+ECONNRESET+mean%3F&kind=retrieval&mode=sparse&top_k=10&rerank=false&candidate_k=30",
    );
    expect(await screen.findByLabelText("Question")).toHaveValue("What does ECONNRESET mean?");
    expect(screen.getByLabelText("Retrieval", { exact: true })).toBeChecked();
    expect(screen.getByLabelText("Retrieval mode")).toHaveValue("sparse");
    expect(screen.getByLabelText("Results")).toHaveValue(10);
    expect(screen.getByLabelText("Rerank")).toHaveValue("off");
    expect(screen.getByLabelText("Candidates per retriever")).toHaveValue(30);
    expect(requests.filter((r) => r.method === "POST")).toEqual([]);
  });
```

`api()` returns `mockApi(...)`, which returns `{ requests, fetchMock }`.

- [ ] **Step 6: Run it to verify it fails**

Run: `npx vitest run src/pages/PlaygroundPage.test.tsx -t "linked query"`
Expected: FAIL, the question field is empty.

- [ ] **Step 7: Read the URL in the page**

In `web/src/pages/PlaygroundPage.tsx`:

1. Add `import { useSearchParams } from "react-router";` and add `paramsFromSearch` to the import from `../lib/playgroundParams`.
2. After `const [collection] = useCollectionParam();` add `const [searchParams] = useSearchParams();`.
3. Replace the `initial` line and the `QueryBar` key with:

```tsx
  const linked = paramsFromSearch(searchParams, collection);
  const initial =
    draft && draft.params.collection === collection ? draft.params : (linked ?? defaultParams(collection));
```

```tsx
        key={`${collection}-${draft?.version ?? 0}-${linked?.question ?? ""}`}
```

The `linked` line goes after the `if (!collection)` early return, where `collection` is a string; `useSearchParams` stays above it with the other hooks.

- [ ] **Step 8: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add web/src/lib/playgroundParams.ts web/src/lib/playgroundParams.test.ts web/src/pages/PlaygroundPage.tsx web/src/pages/PlaygroundPage.test.tsx
git commit -m "Start the playground from a question and parameters in its URL"
```

---

### Task 4: Evaluation queries and test fixtures

The hooks are exercised by the page tests of the following tasks; this task adds them with the fixtures those tests use.

**Files:**
- Create: `web/src/api/evaluation.ts`, `web/src/test/evalFixtures.ts`

- [ ] **Step 1: Write the hooks**

Create `web/src/api/evaluation.ts`:

```ts
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isActive } from "../lib/evaluation";
import { apiJson } from "./client";
import type {
  EvalComparison,
  EvalResultPage,
  EvalRun,
  EvalRunPage,
  EvalSetCreated,
  EvalSetDetail,
  EvalSetPage,
} from "./types";

const enc = encodeURIComponent;
const POLL_MS = 1000;
export const RESULTS_PAGE_SIZE = 50;

function base(collection: string): string {
  return `/collections/${enc(collection)}`;
}

export const evalKeys = {
  all: (c: string) => ["evaluation", c] as const,
  sets: (c: string) => ["evaluation", c, "sets"] as const,
  set: (c: string, id: string) => ["evaluation", c, "set", id] as const,
  runs: (c: string, setId: string) => ["evaluation", c, "runs", setId] as const,
  run: (c: string, id: string) => ["evaluation", c, "run", id] as const,
  results: (c: string, id: string, sort: string, errorsOnly: boolean, offset: number) =>
    ["evaluation", c, "results", id, sort, errorsOnly, offset] as const,
  compare: (c: string, baseId: string, candidateId: string, metric: string | null) =>
    ["evaluation", c, "compare", baseId, candidateId, metric ?? ""] as const,
};

export function useEvalSets(collection: string) {
  return useQuery({
    queryKey: evalKeys.sets(collection),
    queryFn: () => apiJson<EvalSetPage>(`${base(collection)}/eval-sets?limit=500`),
  });
}

export function useEvalSet(collection: string, setId: string, enabled = true) {
  return useQuery({
    queryKey: evalKeys.set(collection, setId),
    enabled: enabled && setId !== "",
    queryFn: () => apiJson<EvalSetDetail>(`${base(collection)}/eval-sets/${enc(setId)}`),
  });
}

/** Polls every second while a run is queued or running; then refreshes the set list. */
export function useEvalRuns(collection: string, setId: string) {
  const client = useQueryClient();
  return useQuery({
    queryKey: evalKeys.runs(collection, setId),
    queryFn: async () => {
      const runs = await apiJson<EvalRunPage>(
        `${base(collection)}/eval-sets/${enc(setId)}/runs?limit=500`,
      );
      if (!runs.items.some((run) => isActive(run.status))) {
        void client.invalidateQueries({ queryKey: evalKeys.sets(collection) });
      }
      return runs;
    },
    refetchInterval: (query) =>
      query.state.data?.items.some((run) => isActive(run.status)) ? POLL_MS : false,
  });
}

/** Polls every second until the run ends, then refreshes its set's run list. */
export function useEvalRun(collection: string, runId: string) {
  const client = useQueryClient();
  return useQuery({
    queryKey: evalKeys.run(collection, runId),
    queryFn: async () => {
      const run = await apiJson<EvalRun>(`${base(collection)}/eval-runs/${enc(runId)}`);
      if (!isActive(run.status)) {
        void client.invalidateQueries({ queryKey: evalKeys.runs(collection, run.set_id) });
      }
      return run;
    },
    refetchInterval: (query) => {
      const run = query.state.data;
      return run && isActive(run.status) ? POLL_MS : false;
    },
  });
}

export function useEvalResults(
  collection: string,
  runId: string,
  options: { sort: string; errorsOnly: boolean; offset: number; enabled: boolean },
) {
  const { sort, errorsOnly, offset, enabled } = options;
  return useQuery({
    queryKey: evalKeys.results(collection, runId, sort, errorsOnly, offset),
    enabled,
    queryFn: () => {
      const search = new URLSearchParams({
        limit: String(RESULTS_PAGE_SIZE),
        offset: String(offset),
        sort,
      });
      if (errorsOnly) {
        search.set("filter", "errors");
      }
      return apiJson<EvalResultPage>(
        `${base(collection)}/eval-runs/${enc(runId)}/results?${search.toString()}`,
      );
    },
    placeholderData: keepPreviousData,
  });
}

export function useEvalComparison(
  collection: string,
  baseId: string,
  candidateId: string,
  metric: string | null,
) {
  return useQuery({
    queryKey: evalKeys.compare(collection, baseId, candidateId, metric),
    queryFn: () => {
      const search = new URLSearchParams({ base: baseId, candidate: candidateId });
      if (metric) {
        search.set("metric", metric);
      }
      return apiJson<EvalComparison>(`${base(collection)}/eval-runs/compare?${search.toString()}`);
    },
    placeholderData: keepPreviousData,
  });
}

export function useUploadEvalSet(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, description, file }: { name: string; description: string; file: File }) => {
      const form = new FormData();
      form.append("name", name);
      if (description) {
        form.append("description", description);
      }
      form.append("file", file, file.name);
      return apiJson<EvalSetCreated>(`${base(collection)}/eval-sets`, { method: "POST", body: form });
    },
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.sets(collection) }),
  });
}

export function useDeleteEvalSet(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (setId: string) =>
      apiJson<void>(`${base(collection)}/eval-sets/${enc(setId)}`, { method: "DELETE" }),
    onSuccess: (_result, setId) => {
      client.removeQueries({ queryKey: evalKeys.set(collection, setId) });
      client.removeQueries({ queryKey: evalKeys.runs(collection, setId) });
      return client.invalidateQueries({ queryKey: evalKeys.sets(collection) });
    },
  });
}

/** Starting a run refreshes every evaluation query of the collection, which starts polling. */
export function useStartEvalRun(collection: string, setId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      apiJson<EvalRun>(`${base(collection)}/eval-sets/${enc(setId)}/runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.all(collection) }),
  });
}

export function useCancelEvalRun(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (runId: string) =>
      apiJson<EvalRun>(`${base(collection)}/eval-runs/${enc(runId)}/cancel`, { method: "POST" }),
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.all(collection) }),
  });
}
```

- [ ] **Step 2: Write the fixtures**

Create `web/src/test/evalFixtures.ts`:

```ts
import type {
  EvalAggregates,
  EvalAnswerSummary,
  EvalComparison,
  EvalItem,
  EvalResult,
  EvalResultError,
  EvalResultOk,
  EvalRun,
  EvalRunParams,
  EvalSetDetail,
  EvalSetSummary,
  EvalSnapshot,
} from "../api/types";

export const ITEMS: EvalItem[] = [
  {
    id: "reset",
    question: "What does ECONNRESET mean?",
    relevant: { "errors.md": 1 },
    answers: ["the peer reset the connection"],
    answerable: true,
  },
  {
    id: "timeout",
    question: "What does ETIMEDOUT mean?",
    relevant: { "timeouts.md": 1, "gone.md": 2 },
    answers: [],
    answerable: true,
  },
  {
    id: "wifi",
    question: "What is the office wifi password?",
    relevant: {},
    answers: [],
    answerable: false,
  },
];

export const PARAMS: EvalRunParams = {
  mode: "hybrid",
  rerank: null,
  candidate_k: null,
  filters: null,
  k_values: [1, 5, 10],
  answers: false,
  top_k: null,
  budget_tokens: null,
  temperature: null,
  max_tokens: null,
};

export const ANSWER_PARAMS: EvalRunParams = { ...PARAMS, answers: true, top_k: 5 };

export const SNAPSHOT: EvalSnapshot = {
  collection_revision: 4,
  documents: 2,
  chunks: 7,
  embedding: { provider: "fastembed", model: "BAAI/bge-small-en-v1.5" },
  reranker: null,
  generation: null,
  rag_engine: "0.1.0",
};

/** A finished run of the three items: two judged questions, one failed question. */
export const AGGREGATES: EvalAggregates = {
  questions: 3,
  judged: 2,
  errors: 1,
  partial: false,
  retrieval: {
    "hit_rate@1": 0.5,
    "mrr@1": 0.5,
    "ndcg@1": 0.5,
    "precision@1": 0.5,
    "recall@1": 0.25,
    "hit_rate@5": 1,
    "mrr@5": 0.75,
    "ndcg@5": 0.6934,
    "precision@5": 0.3,
    "recall@5": 0.75,
    "hit_rate@10": 1,
    "mrr@10": 0.75,
    "ndcg@10": 0.6934,
    "precision@10": 0.15,
    "recall@10": 0.75,
  },
  latency: {
    retrieval_total: { mean_ms: 12.5, p50_ms: 11.2, p95_ms: 20.1, max_ms: 21 },
    dense: { mean_ms: 6.1, p50_ms: 5.9, p95_ms: 9.8, max_ms: 10 },
  },
};

export function evalRun(overrides: Partial<EvalRun> = {}): EvalRun {
  return {
    id: "run-1",
    set_id: "set-1",
    collection: "handbook",
    status: "completed",
    params: PARAMS,
    snapshot: SNAPSHOT,
    total: 3,
    processed: 3,
    errors: 1,
    aggregates: AGGREGATES,
    error: null,
    created_at: "2026-12-01T10:00:00Z",
    started_at: "2026-12-01T10:00:01Z",
    finished_at: "2026-12-01T10:00:05Z",
    ...overrides,
  };
}

export const ANSWER_AGGREGATES: EvalAnswerSummary = {
  answers: 2,
  answerable: 2,
  unanswerable: 0,
  scored_answers: 1,
  exact_match: 0,
  token_f1: 0.8,
  contains_answer: 1,
  contains_answer_when_answered: 1,
  citation_validity: 1,
  mean_citation_lexical_support: 0.9,
  low_support_citation_rate: 0,
  unsupported_rate: 0,
  false_abstention_rate: 0.5,
  correct_abstention_rate: null,
  mean_context_tokens: 40,
  prompt_tokens: 240,
  completion_tokens: 18,
  generation_latency: { mean_ms: 210, p50_ms: 210, p95_ms: 230, max_ms: 231 },
};

export const SET_SUMMARY: EvalSetSummary = {
  id: "set-1",
  collection: "handbook",
  name: "smoke",
  description: "Three handbook questions",
  item_count: 3,
  created_at: "2026-12-01T09:00:00Z",
  latest_run: evalRun(),
};

export const SET_DETAIL: EvalSetDetail = { ...SET_SUMMARY, items: ITEMS };

export const RESULT_RESET: EvalResultOk = {
  position: 0,
  item_id: "reset",
  ranked_documents: [
    { source_key: "errors.md", document_id: "doc-errors", title: "Errors", score: 0.9, score_kind: "rrf" },
  ],
  metrics: { "ndcg@10": 1, "recall@10": 1 },
  first_relevant_rank: 1,
  retrieval_latency_ms: 12,
  stage_latency_ms: { dense: 6 },
  missing_documents: [],
};

export const RESULT_TIMEOUT: EvalResultOk = {
  position: 1,
  item_id: "timeout",
  ranked_documents: [
    { source_key: "errors.md", document_id: "doc-errors", title: "Errors", score: 0.8, score_kind: "rrf" },
    { source_key: "timeouts.md", document_id: "doc-timeouts", title: "Timeouts", score: 0.7, score_kind: "rrf" },
  ],
  metrics: { "ndcg@10": 0.3869, "recall@10": 0.5 },
  first_relevant_rank: 2,
  retrieval_latency_ms: 11.2,
  stage_latency_ms: { dense: 5.9 },
  missing_documents: ["gone.md"],
};

export const RESULT_FAILED: EvalResultError = {
  position: 2,
  item_id: "wifi",
  error: { code: "retrieval_error", message: "the vector store did not answer" },
};

/** As the server returns them sorted by ndcg@10: weakest first, errors last. */
export const RESULTS: EvalResult[] = [RESULT_TIMEOUT, RESULT_RESET, RESULT_FAILED];

export const ANSWER_RESULT: EvalResultOk = {
  ...RESULT_RESET,
  answer: {
    status: "answered",
    text: "The peer reset the connection [1].",
    answerable: true,
    valid_citations: 1,
    invalid_citations: 0,
    context_tokens: 40,
    citation_lexical_support: [0.9],
    prompt_tokens: 120,
    completion_tokens: 9,
    generation_latency_ms: 210,
    exact_match: 0,
    token_f1: 0.8,
    contains_answer: 1,
    citations: [{ marker: 1, source_key: "errors.md", chunk_id: "chunk-0", lexical_support: 0.9 }],
  },
};

export function resultPage(items: EvalResult[], total = items.length, nextOffset: number | null = null) {
  return { items, limit: 50, offset: 0, next_offset: nextOffset, total };
}

export const COMPARISON: EvalComparison = {
  base: "run-1",
  candidate: "run-2",
  set_id: "set-1",
  metric: "ndcg@10",
  metrics: [
    { name: "ndcg@10", base: 0.6934, candidate: 0.5, difference: -0.1934, higher_is_better: true },
    { name: "recall@10", base: 0.75, candidate: 0.75, difference: 0, higher_is_better: true },
    {
      name: "retrieval_latency_p50_ms",
      base: 11.2,
      candidate: 9.1,
      difference: -2.1,
      higher_is_better: false,
    },
  ],
  snapshot_changes: [{ field: "collection_revision", base: 4, candidate: 5 }],
  parameter_changes: [{ field: "mode", base: "hybrid", candidate: "sparse" }],
  questions: {
    regressed: [
      {
        position: 1,
        item_id: "timeout",
        question: "What does ETIMEDOUT mean?",
        base: 0.3869,
        candidate: 0,
        difference: -0.3869,
      },
    ],
    improved: [],
    unchanged: [
      {
        position: 0,
        item_id: "reset",
        question: "What does ECONNRESET mean?",
        base: 1,
        candidate: 1,
        difference: 0,
      },
    ],
    errors: [
      {
        position: 2,
        item_id: "wifi",
        question: "What is the office wifi password?",
        base_error: null,
        candidate_error: { code: "retrieval_error", message: "the vector store did not answer" },
      },
    ],
  },
  unscored: 0,
  skipped: 0,
  partial: { base: false, candidate: false },
};
```

- [ ] **Step 3: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS (nothing uses the new modules yet; the type check validates the fixtures against the types).

- [ ] **Step 4: Commit**

```bash
git add web/src/api/evaluation.ts web/src/test/evalFixtures.ts
git commit -m "Add evaluation queries and test fixtures"
```

---
### Task 5: Navigation and the Sets screen

**Files:**
- Create: `web/src/evaluation/evaluation.css`, `web/src/evaluation/NeedCollection.tsx`, `web/src/evaluation/SetExamples.tsx`, `web/src/pages/EvaluationSetsPage.tsx`, `web/src/pages/EvaluationSetsPage.test.tsx`
- Modify: `web/src/components/AppShell.tsx`, `web/src/components/AppShell.test.tsx`, `web/src/routes.tsx`

- [ ] **Step 1: Write the failing tests**

In `web/src/components/AppShell.test.tsx`, change the navigation list in the first test to:

```ts
    for (const name of ["Collections", "Playground", "Evaluation", "Ingestion", "System"]) {
```

Create `web/src/pages/EvaluationSetsPage.test.tsx`:

```ts
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalSetSummary } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { evalRun, SET_SUMMARY } from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation?collection=handbook";

function api(lists: EvalSetSummary[][] = [[SET_SUMMARY]], remove = () => new Response(null, { status: 204 })) {
  let call = 0;
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\?/,
      () => jsonResponse(page(lists[Math.min(call++, lists.length - 1)] ?? [], null, 500)),
    ],
    ["DELETE", /^\/collections\/handbook\/eval-sets\/set-1$/, remove],
  ]);
}

describe("EvaluationSetsPage", () => {
  test("asks for a collection first", async () => {
    api();
    renderApp("/evaluation");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("lists sets with their question count and latest run", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Evaluation sets" });
    const row = within(table).getByRole("row", { name: /smoke/ });
    expect(row).toHaveTextContent("3");
    expect(row).toHaveTextContent("Completed");
    expect(row).toHaveTextContent("nDCG@10 0.693");
    expect(within(row).getByRole("link", { name: "smoke" })).toHaveAttribute(
      "href",
      "/evaluation/sets/set-1?collection=handbook",
    );
  });

  test("a set without runs says so", async () => {
    api([[{ ...SET_SUMMARY, latest_run: null }]]);
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Evaluation sets" });
    expect(within(table).getByRole("row", { name: /smoke/ })).toHaveTextContent("No runs yet");
  });

  test("the empty state shows JSONL and CSV examples", async () => {
    api([[]]);
    renderApp(PATH);
    const empty = await screen.findByRole("region", { name: "Upload your first evaluation set" });
    expect(within(empty).getByRole("heading", { name: "JSON Lines" })).toBeInTheDocument();
    expect(empty).toHaveTextContent('"answerable": false');
    expect(empty).toHaveTextContent("id,question,relevant,answers,answerable");
  });

  test("deletes a set after its name is typed", async () => {
    const { requests } = api([[SET_SUMMARY], []]);
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete smoke" }));
    await userEvent.type(screen.getByLabelText("Type smoke to confirm"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Delete set" }));
    expect(
      await screen.findByRole("region", { name: "Upload your first evaluation set" }),
    ).toBeInTheDocument();
    expect(requests.some((r) => r.method === "DELETE")).toBe(true);
  });

  test("a set with a run in progress is not deleted", async () => {
    api([[{ ...SET_SUMMARY, latest_run: evalRun({ status: "running" }) }]], () =>
      jsonResponse(
        {
          error: {
            code: "conflict",
            message: "this set has a run in progress; cancel it first",
            request_id: "r1",
          },
        },
        409,
      ),
    );
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete smoke" }));
    await userEvent.type(screen.getByLabelText("Type smoke to confirm"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Delete set" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "this set has a run in progress; cancel it first",
      ),
    );
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Evaluation sets" });
    await expectNoAxeViolations(container);
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvaluationSetsPage.test.tsx src/components/AppShell.test.tsx`
Expected: FAIL; there is no Evaluation link and `/evaluation` renders the not-found page.

- [ ] **Step 3: Add the styles**

Create `web/src/evaluation/evaluation.css`:

```css
/* Evaluation screens. Tokens only; a change always carries a sign and a word, not colour alone. */

.muted {
  color: var(--text-muted);
}

.notice-warning {
  border-color: var(--warning);
}

.form-grid {
  display: grid;
  grid-template-columns: max-content minmax(0, 28rem);
  align-items: center;
  gap: var(--space-2) var(--space-4);
  margin-bottom: var(--space-4);
}

.form-grid .form-wide {
  grid-column: 1 / -1;
}

.form-grid textarea {
  min-height: 48px;
  font-family: var(--font-mono);
}

.form-grid fieldset {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: max-content minmax(0, 12rem);
  align-items: center;
  gap: var(--space-2) var(--space-4);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  padding: var(--space-3);
}

.form-grid legend {
  color: var(--text-secondary);
}

.check-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1) var(--space-3);
}

.set-examples pre {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  padding: var(--space-3);
  overflow-x: auto;
  font-size: var(--text-xs);
}

.problem-list,
.missing-list {
  margin: var(--space-2) 0 0;
  padding-left: var(--space-6);
}

.run-progress {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}

.run-progress progress {
  width: 8rem;
}

.table-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-3);
  margin: var(--space-3) 0;
}

.metric-table {
  width: auto;
  min-width: 24rem;
}

.result-detail {
  display: grid;
  gap: var(--space-2);
  padding: var(--space-2) 0;
}

.result-detail h3 {
  margin: var(--space-2) 0 0;
  font-size: var(--text-md);
}

.ranked-list {
  margin: 0;
  padding-left: var(--space-6);
}

.ranked-list li {
  margin-bottom: var(--space-1);
}

.answer-text {
  max-width: 70ch;
  line-height: 1.6;
}

.delta-better {
  color: var(--success);
}

.delta-worse {
  color: var(--danger);
}

.delta-unchanged {
  color: var(--text-secondary);
}

.collapsible summary {
  cursor: pointer;
  margin: var(--space-3) 0;
}
```

- [ ] **Step 4: Add the shared pieces**

Create `web/src/evaluation/NeedCollection.tsx`:

```tsx
import { EmptyState } from "../components/EmptyState";

/** What an evaluation page shows before a collection is chosen. */
export function NeedCollection({ title }: { title: string }) {
  return (
    <>
      <h1>{title}</h1>
      <EmptyState title="Choose a collection">
        Pick the collection whose evaluation sets you want from the selector at the top of the page.
      </EmptyState>
    </>
  );
}
```

Create `web/src/evaluation/SetExamples.tsx`:

```tsx
const JSONL = `{"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"], "answers": ["the peer reset the connection"]}
{"question": "Which timeout applies to uploads?", "relevant": {"limits.md": 2, "faq.md": 1}}
{"question": "What is the office wifi password?", "answerable": false}`;

const CSV = `id,question,relevant,answers,answerable
reset,What does ECONNRESET mean?,errors.md,the peer reset the connection,true
,Which timeout applies to uploads?,limits.md:2;faq.md,,
,What is the office wifi password?,,,false`;

export function SetExamples() {
  return (
    <div className="set-examples">
      <p>
        Each question names the documents that should come back, by file name. Grades from 1 to
        10 are optional. A question marked unanswerable checks that the answer abstains.
      </p>
      <h3>JSON Lines</h3>
      <pre className="mono">{JSONL}</pre>
      <h3>CSV</h3>
      <pre className="mono">{CSV}</pre>
    </div>
  );
}
```

- [ ] **Step 5: Write the page**

Create `web/src/pages/EvaluationSetsPage.tsx`:

```tsx
import { Fragment, useState } from "react";
import { Link } from "react-router";
import { useDeleteEvalSet, useEvalSets } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { ConfirmByName } from "../components/ConfirmByName";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { SetExamples } from "../evaluation/SetExamples";
import { useCollectionParam } from "../hooks/useCollectionParam";
import {
  evalLink,
  formatScore,
  headlineMetric,
  headlineValue,
  metricLabel,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatCount, formatDateTime } from "../lib/format";

function LatestRun({ run }: { run: EvalRun | null }) {
  if (!run) {
    return <span className="muted">No runs yet</span>;
  }
  return (
    <>
      <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>{" "}
      <span className="mono">
        {metricLabel(headlineMetric(run.params))} {formatScore(headlineValue(run))}
      </span>{" "}
      <span className="muted">{formatDateTime(run.created_at)}</span>
    </>
  );
}

function SetList({ collection }: { collection: string }) {
  const sets = useEvalSets(collection);
  const remove = useDeleteEvalSet(collection);
  const [deleting, setDeleting] = useState<string | null>(null);

  if (sets.isPending) {
    return <Skeleton rows={4} />;
  }
  if (sets.isError) {
    return <ErrorNotice error={sets.error} onRetry={() => void sets.refetch()} />;
  }
  if (sets.data.items.length === 0) {
    return (
      <EmptyState title="Upload your first evaluation set" action={<SetExamples />}>
        A set is a file of questions with the documents that should come back. Runs measure how
        well the collection finds them, and comparing runs shows what a change did.
      </EmptyState>
    );
  }
  return (
    <>
      {remove.isError && <ErrorNotice error={remove.error} />}
      <table className="data-table">
        <caption className="visually-hidden">Evaluation sets</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col" className="num">
              Questions
            </th>
            <th scope="col">Latest run</th>
            <th scope="col">Created</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {sets.data.items.map((set) => (
            <Fragment key={set.id}>
              <tr>
                <td>
                  <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.id)}`, collection)}>
                    {set.name}
                  </Link>
                  {set.description && <div className="muted">{set.description}</div>}
                </td>
                <td className="num">{formatCount(set.item_count)}</td>
                <td>
                  <LatestRun run={set.latest_run} />
                </td>
                <td>{formatDateTime(set.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Delete ${set.name}`}
                    onClick={() => {
                      remove.reset();
                      setDeleting(set.id);
                    }}
                  >
                    Delete
                  </button>
                </td>
              </tr>
              {deleting === set.id && (
                <tr>
                  <td colSpan={5}>
                    <ConfirmByName
                      name={set.name}
                      action="Delete set"
                      consequence={`Deleting ${set.name} removes the set, its runs and their results.`}
                      pending={remove.isPending}
                      onConfirm={() => remove.mutate(set.id, { onSuccess: () => setDeleting(null) })}
                      onCancel={() => setDeleting(null)}
                    />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </>
  );
}

export function EvaluationSetsPage() {
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation" />;
  }
  return (
    <>
      <div className="page-header">
        <h1>Evaluation</h1>
        <span className="page-summary">
          in <span className="mono">{collection}</span>
        </span>
      </div>
      <SetList collection={collection} />
    </>
  );
}
```

- [ ] **Step 6: Route and navigation**

In `web/src/routes.tsx`, add `import { EvaluationSetsPage } from "./pages/EvaluationSetsPage";` and, after the `playground` route, `{ path: "evaluation", element: <EvaluationSetsPage /> },`.

In `web/src/components/AppShell.tsx`, insert into `NAV` after the Playground entry:

```ts
  { to: "/evaluation", label: "Evaluation" },
```

`NavLink` matches by prefix, so the item stays current on `/evaluation/sets/…`, `/evaluation/runs/…` and `/evaluation/compare`.

- [ ] **Step 7: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add web/src/evaluation web/src/pages/EvaluationSetsPage.tsx web/src/pages/EvaluationSetsPage.test.tsx web/src/routes.tsx web/src/components/AppShell.tsx web/src/components/AppShell.test.tsx
git commit -m "Add the console's evaluation sets screen"
```

---

### Task 6: Upload a set

**Files:**
- Create: `web/src/evaluation/UploadSetForm.tsx`
- Modify: `web/src/pages/EvaluationSetsPage.tsx`, `web/src/pages/EvaluationSetsPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

In `web/src/pages/EvaluationSetsPage.test.tsx`, add `type RecordedRequest` to the import from `../test/fetch`, add this helper after `api`, and add the tests inside the `describe` block:

```ts
const CREATED = {
  ...SET_SUMMARY,
  latest_run: null,
  missing_documents: [{ source_key: "gone.md", item_ids: ["timeout"] }],
};

function uploadApi(answer: (request: RecordedRequest) => Response) {
  const uploads: FormData[] = [];
  const handle = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook\/eval-sets\?/, () => jsonResponse(page([], null, 500))],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets$/,
      (request) => {
        uploads.push(request.body as FormData);
        return answer(request);
      },
    ],
  ]);
  return { ...handle, uploads };
}

async function fillUpload(name = "smoke") {
  await userEvent.type(await screen.findByLabelText("Name"), name);
  await userEvent.type(screen.getByLabelText("Description (optional)"), "Three questions");
  await userEvent.upload(
    screen.getByLabelText("File"),
    new File(['{"question": "x"}\n'], "smoke.jsonl", { type: "application/jsonl" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Upload set" }));
}
```

```ts
  test("uploads a set and lists documents missing from the collection", async () => {
    const { uploads } = uploadApi(() => jsonResponse(CREATED, 201));
    renderApp(PATH);
    await fillUpload();
    const status = await screen.findByRole("status", { name: "" });
    expect(status).toHaveTextContent("Uploaded smoke with 3 questions.");
    expect(status).toHaveTextContent("1 judged document is not in the collection.");
    expect(within(status).getByRole("list", { name: "Documents missing from the collection" })).toHaveTextContent(
      "gone.md, cited by timeout",
    );
    expect(within(status).getByRole("link", { name: "smoke" })).toHaveAttribute(
      "href",
      "/evaluation/sets/set-1?collection=handbook",
    );
    expect(uploads[0]?.get("name")).toBe("smoke");
    expect(uploads[0]?.get("description")).toBe("Three questions");
    expect((uploads[0]?.get("file") as File).name).toBe("smoke.jsonl");
    expect(screen.getByLabelText("Name")).toHaveValue("");
  });

  test("lists every problem in a rejected file with its line", async () => {
    uploadApi(() =>
      jsonResponse(
        {
          error: {
            code: "eval_set_rejected",
            message: "the evaluation set has 2 problems",
            request_id: "r1",
            details: [
              { line: 3, message: "question must not be blank" },
              { line: null, message: "the set has no answerable questions" },
            ],
          },
        },
        422,
      ),
    );
    renderApp(PATH);
    await fillUpload();
    const list = await screen.findByRole("list", { name: "Problems in the file" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Line 3: question must not be blank");
    expect(items[1]).toHaveTextContent("File: the set has no answerable questions");
  });

  test("a name already in use shows the server's message", async () => {
    uploadApi(() =>
      jsonResponse(
        {
          error: {
            code: "conflict",
            message: "An evaluation set named 'smoke' already exists.",
            request_id: "r2",
          },
        },
        409,
      ),
    );
    renderApp(PATH);
    await fillUpload();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "An evaluation set named 'smoke' already exists.",
    );
  });

  test("asks for a name and a file before uploading", async () => {
    const { uploads } = uploadApi(() => jsonResponse(CREATED, 201));
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Upload set" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a name for the set.");
    await userEvent.type(screen.getByLabelText("Name"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Upload set" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a JSONL or CSV file.");
    expect(uploads).toEqual([]);
  });
```

The success notice has `role="status"`; the `name: ""` filter skips the loading skeleton, whose `role="status"` carries the name "Loading".

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvaluationSetsPage.test.tsx`
Expected: FAIL, there is no "Name" field.

- [ ] **Step 3: Write the form**

Create `web/src/evaluation/UploadSetForm.tsx`:

```tsx
import { useId, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useUploadEvalSet } from "../api/evaluation";
import { ApiError } from "../api/errors";
import type { EvalSetCreated } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { evalLink, plural } from "../lib/evaluation";

interface Problem {
  line: number | null;
  message: string;
}

function problemsOf(error: unknown): Problem[] | null {
  if (!(error instanceof ApiError) || error.code !== "eval_set_rejected" || !Array.isArray(error.details)) {
    return null;
  }
  return error.details.filter(
    (p): p is Problem => typeof p === "object" && p !== null && "message" in p,
  );
}

function Rejected({ problems }: { problems: Problem[] }) {
  return (
    <div role="alert" className="notice notice-error">
      <p className="notice-title">The file was not accepted. Fix these problems and upload it again.</p>
      <ul className="problem-list" aria-label="Problems in the file">
        {problems.map((p, i) => (
          <li key={i}>
            {p.line === null ? "File" : `Line ${p.line}`}: {p.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Uploaded({ set, collection }: { set: EvalSetCreated; collection: string }) {
  const missing = set.missing_documents;
  return (
    <div role="status" className={`notice${missing.length > 0 ? " notice-warning" : ""}`}>
      <p className="notice-title">
        Uploaded{" "}
        <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.id)}`, collection)}>{set.name}</Link>{" "}
        with {plural(set.item_count, "question")}.
      </p>
      {missing.length > 0 && (
        <>
          <p className="notice-meta">
            {missing.length === 1
              ? "1 judged document is not in the collection."
              : `${missing.length} judged documents are not in the collection.`}{" "}
            They still count as relevant, so recall stays lower until they are uploaded.
          </p>
          <ul className="missing-list" aria-label="Documents missing from the collection">
            {missing.map((m) => (
              <li key={m.source_key}>
                <span className="mono">{m.source_key}</span>, cited by {m.item_ids.join(", ")}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export function UploadSetForm({ collection }: { collection: string }) {
  const upload = useUploadEvalSet(collection);
  const id = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const problems = problemsOf(upload.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setLocalError("Enter a name for the set.");
      return;
    }
    if (!file) {
      setLocalError("Choose a JSONL or CSV file.");
      return;
    }
    setLocalError(null);
    upload.mutate(
      { name: name.trim(), description: description.trim(), file },
      {
        onSuccess: () => {
          setName("");
          setDescription("");
          setFile(null);
          if (fileRef.current) {
            fileRef.current.value = "";
          }
        },
      },
    );
  }

  return (
    <section aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>Upload set</h2>
      <form className="form-grid" onSubmit={submit} noValidate>
        <label htmlFor={`${id}-name`}>Name</label>
        <input
          id={`${id}-name`}
          value={name}
          maxLength={100}
          autoComplete="off"
          onChange={(event) => setName(event.target.value)}
        />
        <label htmlFor={`${id}-description`}>Description (optional)</label>
        <input
          id={`${id}-description`}
          value={description}
          maxLength={1000}
          autoComplete="off"
          onChange={(event) => setDescription(event.target.value)}
        />
        <label htmlFor={`${id}-file`}>File</label>
        <input
          id={`${id}-file`}
          ref={fileRef}
          type="file"
          accept=".jsonl,.csv"
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null);
            upload.reset();
          }}
        />
        <p className="hint form-wide">
          JSON Lines or CSV, up to 1,000 questions unless the server allows more. Sets can't be
          edited: upload a new set to change one.
        </p>
        <div className="form-wide">
          <button type="submit" className="primary" disabled={upload.isPending}>
            Upload set
          </button>
        </div>
      </form>
      {localError && (
        <p role="alert" className="field-error">
          {localError}
        </p>
      )}
      {problems ? <Rejected problems={problems} /> : upload.isError && <ErrorNotice error={upload.error} />}
      {upload.isSuccess && <Uploaded set={upload.data} collection={collection} />}
    </section>
  );
}
```

- [ ] **Step 4: Put it on the page**

In `web/src/pages/EvaluationSetsPage.tsx`, add `import { UploadSetForm } from "../evaluation/UploadSetForm";` and render `<UploadSetForm collection={collection} />` between the page header and `<SetList collection={collection} />`.

- [ ] **Step 5: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS, including the accessibility test with the form present.

- [ ] **Step 6: Commit**

```bash
git add web/src/evaluation/UploadSetForm.tsx web/src/pages/EvaluationSetsPage.tsx web/src/pages/EvaluationSetsPage.test.tsx
git commit -m "Upload evaluation sets from the console"
```

---

### Task 7: The Set screen: runs and questions

**Files:**
- Create: `web/src/evaluation/RunStartError.tsx`, `web/src/evaluation/RunsTable.tsx`, `web/src/evaluation/QuestionsSection.tsx`, `web/src/pages/EvalSetPage.tsx`, `web/src/pages/EvalSetPage.test.tsx`
- Modify: `web/src/routes.tsx`

- [ ] **Step 1: Write the failing tests**

Create `web/src/pages/EvalSetPage.test.tsx`:

```ts
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalRun, ModelInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { evalRun, PARAMS, SET_DETAIL, SNAPSHOT } from "../test/evalFixtures";
import { jsonResponse, mockApi, type RecordedRequest } from "../test/fetch";
import { HANDBOOK, MODELS, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/sets/set-1?collection=handbook";

const NEWER = evalRun({
  id: "run-2",
  created_at: "2026-12-01T11:00:00Z",
  snapshot: { ...SNAPSHOT, collection_revision: 5 },
});

function api(
  options: { runs?: EvalRun[][]; models?: ModelInfo; start?: (request: RecordedRequest) => Response } = {},
) {
  const runs = options.runs ?? [[evalRun()]];
  let poll = 0;
  const started: unknown[] = [];
  const handle = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/models$/, () => jsonResponse(options.models ?? MODELS)],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/,
      () => jsonResponse(page(runs[Math.min(poll++, runs.length - 1)] ?? [], null, 500)),
    ],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs$/,
      (request) => {
        started.push(JSON.parse(request.body as string));
        return options.start
          ? options.start(request)
          : jsonResponse(evalRun({ id: "run-9", status: "queued", processed: 0, aggregates: null }), 202);
      },
    ],
    [
      "POST",
      /^\/collections\/handbook\/eval-runs\/[^/]+\/cancel$/,
      () => jsonResponse(evalRun({ status: "running" }), 202),
    ],
  ]);
  return { ...handle, started };
}

describe("EvalSetPage", () => {
  test("shows the set and its questions", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "smoke" })).toBeInTheDocument();
    expect(screen.getByText("Three handbook questions")).toBeInTheDocument();
    await userEvent.click(screen.getByText("Questions (3)"));
    const table = screen.getByRole("table", { name: "Questions in the set" });
    expect(within(table).getByRole("row", { name: /ETIMEDOUT/ })).toHaveTextContent(
      "timeouts.md, gone.md (grade 2)",
    );
    expect(within(table).getByRole("row", { name: /wifi/ })).toHaveTextContent("Unanswerable");
  });

  test("lists runs with their parameters and headline metrics", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const row = within(table).getAllByRole("row")[1];
    expect(row).toHaveTextContent("Completed");
    expect(row).toHaveTextContent("1 failed question");
    expect(row).toHaveTextContent("hybrid · server rerank · k 1, 5, 10");
    expect(row).toHaveTextContent("0.693");
    expect(row).toHaveTextContent("0.750");
  });

  test("shows progress while a run is in progress and cancels it", async () => {
    const { requests } = api({
      runs: [
        [evalRun({ status: "running", processed: 1, aggregates: null })],
        [evalRun({ status: "cancelled", processed: 1 })],
      ],
    });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    expect(within(table).getByText("1 of 3")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: /^Cancel the run/ }));
    expect(await within(table).findByText("Cancelled", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(requests.some((r) => r.url.endsWith("/eval-runs/run-1/cancel"))).toBe(true);
  });

  test("marks a run whose collection changed since the previous run", async () => {
    api({ runs: [[NEWER, evalRun()]] });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const [, newer, older] = within(table).getAllByRole("row");
    expect(newer).toHaveTextContent("Collection changed");
    expect(older).not.toHaveTextContent("Collection changed");
  });

  test("compares two selected runs, older as the base", async () => {
    api({ runs: [[NEWER, evalRun()]] });
    const { router } = renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const compare = screen.getByRole("button", { name: "Compare" });
    expect(compare).toBeDisabled();
    for (const box of within(table).getAllByRole("checkbox")) {
      await userEvent.click(box);
    }
    await userEvent.click(compare);
    expect(router.state.location.pathname).toBe("/evaluation/compare");
    expect(router.state.location.search).toBe("?collection=handbook&base=run-1&candidate=run-2");
  });

  test("runs an interrupted run again with the same parameters", async () => {
    const { started } = api({ runs: [[evalRun({ status: "interrupted", processed: 1 })]] });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    await userEvent.click(within(table).getByRole("button", { name: /^Run again/ }));
    expect(started).toEqual([PARAMS]);
  });

  test("a set without runs says how to start one", async () => {
    api({ runs: [[]] });
    renderApp(PATH);
    expect(await screen.findByText(/No runs yet/)).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api({ runs: [[NEWER, evalRun({ status: "running", processed: 1, aggregates: null })]] });
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Runs" });
    await expectNoAxeViolations(container);
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvalSetPage.test.tsx`
Expected: FAIL, the route renders the not-found page.

- [ ] **Step 3: Write `RunStartError`**

Create `web/src/evaluation/RunStartError.tsx`:

```tsx
import { ApiError } from "../api/errors";
import { ErrorNotice } from "../components/ErrorNotice";

/** Why a run did not start, with what to do about it. */
export function RunStartError({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.code === "evaluation_busy") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">Another evaluation is running on this server.</p>
        <p className="notice-meta">
          One run can be in progress at a time, across all collections. Wait for it to finish or
          cancel it, then start this one.
        </p>
      </div>
    );
  }
  if (error instanceof ApiError && error.code === "configuration_error") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">No generation model is configured, so answers can't be evaluated.</p>
        <p className="notice-meta">Run without Evaluate answers, or configure [generation] on the server.</p>
      </div>
    );
  }
  return <ErrorNotice error={error} />;
}
```

- [ ] **Step 4: Write the runs table**

Create `web/src/evaluation/RunsTable.tsx`:

```tsx
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCancelEvalRun, useEvalRuns, useStartEvalRun } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import {
  canRunAgain,
  compareOrder,
  evalLink,
  formatScore,
  isActive,
  maxK,
  paramSummary,
  plural,
  revisionChanges,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatDateTime } from "../lib/format";
import { RunStartError } from "./RunStartError";

function Headline({ run, metric }: { run: EvalRun; metric: "ndcg" | "recall" }) {
  const k = maxK(run.params);
  return (
    <>
      <span className="mono">{formatScore(run.aggregates?.retrieval[`${metric}@${k}`])}</span>{" "}
      <span className="muted">@{k}</span>
    </>
  );
}

export function RunsTable({ collection, setId }: { collection: string; setId: string }) {
  const runs = useEvalRuns(collection, setId);
  const cancel = useCancelEvalRun(collection);
  const rerun = useStartEvalRun(collection, setId);
  const navigate = useNavigate();
  const [selected, setSelected] = useState<string[]>([]);

  let body;
  if (runs.isPending) {
    body = <Skeleton rows={3} />;
  } else if (runs.isError) {
    body = <ErrorNotice error={runs.error} onRetry={() => void runs.refetch()} />;
  } else if (runs.data.items.length === 0) {
    body = <p className="muted">No runs yet. Run the set to measure the collection as it is now.</p>;
  } else {
    const items = runs.data.items;
    const changed = revisionChanges(items);
    const chosen = items.filter((run) => selected.includes(run.id));
    const compare = () => {
      const [a, b] = chosen;
      if (a && b) {
        const { base, candidate } = compareOrder(a, b);
        void navigate(evalLink("/evaluation/compare", collection, { base: base.id, candidate: candidate.id }));
      }
    };
    const toggle = (id: string) =>
      setSelected((current) =>
        current.includes(id) ? current.filter((x) => x !== id) : [...current, id].slice(-2),
      );
    body = (
      <>
        <div className="table-actions">
          <button type="button" disabled={chosen.length !== 2} onClick={compare}>
            Compare
          </button>
          <span className="muted">
            {chosen.length === 2
              ? "Compares the older run (base) with the newer one."
              : "Select two finished runs to compare them."}
          </span>
        </div>
        <table className="data-table">
          <caption className="visually-hidden">Runs</caption>
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Select</span>
              </th>
              <th scope="col">Run</th>
              <th scope="col">Status</th>
              <th scope="col">Parameters</th>
              <th scope="col" className="num">
                nDCG
              </th>
              <th scope="col" className="num">
                Recall
              </th>
              <th scope="col" className="num">
                Contains answer
              </th>
              <th scope="col">
                <span className="visually-hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((run) => {
              const date = formatDateTime(run.created_at);
              const active = isActive(run.status);
              return (
                <tr key={run.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Select the run from ${date}`}
                      checked={selected.includes(run.id)}
                      disabled={active}
                      onChange={() => toggle(run.id)}
                    />
                  </td>
                  <td>
                    <Link to={evalLink(`/evaluation/runs/${encodeURIComponent(run.id)}`, collection)}>
                      {date}
                    </Link>
                  </td>
                  <td>
                    <div className="run-progress">
                      <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>
                      {active && (
                        <>
                          <progress
                            max={run.total || 1}
                            value={run.processed}
                            aria-label={`Progress of the run from ${date}`}
                          />
                          <span>
                            {run.processed} of {run.total}
                          </span>
                        </>
                      )}
                      {!active && run.errors > 0 && (
                        <span className="muted">{plural(run.errors, "failed question")}</span>
                      )}
                      {changed.has(run.id) && <StatusBadge tone="warning">Collection changed</StatusBadge>}
                    </div>
                  </td>
                  <td>{paramSummary(run.params)}</td>
                  <td className="num">
                    <Headline run={run} metric="ndcg" />
                  </td>
                  <td className="num">
                    <Headline run={run} metric="recall" />
                  </td>
                  <td className="num mono">
                    {run.params.answers ? formatScore(run.aggregates?.answers?.contains_answer) : "–"}
                  </td>
                  <td>
                    {active && (
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Cancel the run from ${date}`}
                        disabled={cancel.isPending}
                        onClick={() => cancel.mutate(run.id)}
                      >
                        Cancel
                      </button>
                    )}
                    {canRunAgain(run.status) && (
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Run again with the parameters of the run from ${date}`}
                        disabled={rerun.isPending}
                        onClick={() => rerun.mutate({ ...run.params })}
                      >
                        Run again
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </>
    );
  }

  return (
    <section aria-labelledby="runs-title">
      <h2 id="runs-title">Runs</h2>
      {cancel.isError && <ErrorNotice error={cancel.error} />}
      {rerun.isError && <RunStartError error={rerun.error} />}
      {body}
    </section>
  );
}
```

- [ ] **Step 5: Write the questions section**

Create `web/src/evaluation/QuestionsSection.tsx`:

```tsx
import type { EvalItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatRelevant } from "../lib/evaluation";
import { formatCount } from "../lib/format";

export function QuestionsSection({ items }: { items: EvalItem[] }) {
  return (
    <details className="collapsible">
      <summary>Questions ({formatCount(items.length)})</summary>
      <table className="data-table">
        <caption className="visually-hidden">Questions in the set</caption>
        <thead>
          <tr>
            <th scope="col">ID</th>
            <th scope="col">Question</th>
            <th scope="col">Relevant documents</th>
            <th scope="col">Reference answers</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td className="mono">{item.id}</td>
              <td>{item.question}</td>
              <td>
                {item.answerable ? (
                  formatRelevant(item.relevant)
                ) : (
                  <StatusBadge tone="neutral">Unanswerable</StatusBadge>
                )}
              </td>
              <td>{item.answers.join(" | ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
```

- [ ] **Step 6: Write the page and its route**

Create `web/src/pages/EvalSetPage.tsx`:

```tsx
import { Link, useParams } from "react-router";
import { useEvalSet } from "../api/evaluation";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { QuestionsSection } from "../evaluation/QuestionsSection";
import { RunsTable } from "../evaluation/RunsTable";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink, plural } from "../lib/evaluation";

function SetView({ collection, setId }: { collection: string; setId: string }) {
  const set = useEvalSet(collection, setId);
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb">
      <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
      {set.data && <> / {set.data.name}</>}
    </nav>
  );
  if (set.isPending) {
    return (
      <>
        {crumbs}
        <Skeleton rows={4} />
      </>
    );
  }
  if (set.isError) {
    return (
      <>
        {crumbs}
        <ErrorNotice error={set.error} onRetry={() => void set.refetch()} />
      </>
    );
  }
  const data = set.data;
  return (
    <>
      {crumbs}
      <div className="page-header">
        <h1>{data.name}</h1>
        <span className="page-summary">
          {plural(data.item_count, "question")} in <span className="mono">{collection}</span>
        </span>
      </div>
      {data.description && <p>{data.description}</p>}
      <RunsTable collection={collection} setId={setId} />
      <QuestionsSection items={data.items} />
    </>
  );
}

export function EvalSetPage() {
  const { setId = "" } = useParams();
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation set" />;
  }
  return <SetView collection={collection} setId={setId} />;
}
```

In `web/src/routes.tsx`, add `import { EvalSetPage } from "./pages/EvalSetPage";` and, after the `evaluation` route, `{ path: "evaluation/sets/:setId", element: <EvalSetPage /> },`.

- [ ] **Step 7: Add `canRunAgain`**

The runs table imports `canRunAgain`. Append to `web/src/lib/evaluation.ts`:

```ts
/** Runs that ended without covering the set as asked can be started again with their parameters. */
export function canRunAgain(status: EvalRunStatus): boolean {
  return status === "failed" || status === "cancelled" || status === "interrupted";
}
```

and add to `describe("statuses", ...)` in `web/src/lib/evaluation.test.ts` (with `canRunAgain` added to the import):

```ts
  test("runs that ended early can run again", () => {
    expect(canRunAgain("interrupted")).toBe(true);
    expect(canRunAgain("failed")).toBe(true);
    expect(canRunAgain("completed")).toBe(false);
    expect(canRunAgain("running")).toBe(false);
  });
```

- [ ] **Step 8: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS. If the "shows the set and its questions" test cannot find the table because jsdom does not open `<details>` on a click, replace the click with `screen.getByText("Questions (3)").closest("details")?.setAttribute("open", "")`.

- [ ] **Step 9: Commit**

```bash
git add web/src/evaluation web/src/pages/EvalSetPage.tsx web/src/pages/EvalSetPage.test.tsx web/src/routes.tsx web/src/lib/evaluation.ts web/src/lib/evaluation.test.ts
git commit -m "Show an evaluation set's runs and questions in the console"
```

---

### Task 8: The run form

**Files:**
- Create: `web/src/evaluation/RunForm.tsx`
- Modify: `web/src/pages/EvalSetPage.tsx`, `web/src/pages/EvalSetPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

Add `fireEvent` to the `@testing-library/react` import in `web/src/pages/EvalSetPage.test.tsx`, then add inside the `describe` block:

```ts
  test("starts a run with the chosen parameters", async () => {
    const { started } = api();
    renderApp(PATH);
    await userEvent.selectOptions(await screen.findByLabelText("Retrieval mode"), "sparse");
    await userEvent.selectOptions(screen.getByLabelText("Rerank"), "off");
    await userEvent.type(screen.getByLabelText("Candidates per retriever"), "50");
    await userEvent.clear(screen.getByLabelText("Cut-offs (k)"));
    await userEvent.type(screen.getByLabelText("Cut-offs (k)"), "3, 1");
    fireEvent.change(screen.getByLabelText("Metadata filters (JSON)"), {
      target: { value: '{"team": "net"}' },
    });
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(started).toEqual([
      { k_values: [1, 3], answers: false, mode: "sparse", rerank: false, candidate_k: 50, filters: { team: "net" } },
    ]);
  });

  test("evaluates answers with their options", async () => {
    const { started } = api();
    renderApp(PATH);
    // The checkbox stays disabled until /models answers.
    expect(await screen.findByText(/ollama:qwen2\.5:3b/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Evaluate answers"));
    await userEvent.type(screen.getByLabelText("Chunks for the answer"), "4");
    await userEvent.type(screen.getByLabelText("Temperature"), "0.2");
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(started).toEqual([{ k_values: [1, 5, 10], answers: true, top_k: 4, temperature: 0.2 }]);
  });

  test("answers are unavailable without a generation model", async () => {
    api({ models: { ...MODELS, generation: null } });
    renderApp(PATH);
    const box = await screen.findByLabelText("Evaluate answers");
    await screen.findByText("Unavailable: the server has no generation model configured.");
    expect(box).toBeDisabled();
  });

  test("a remote generation model is said to cost money", async () => {
    api({ models: { ...MODELS, generation: { provider: "openai", model: "gpt-x", remote: true } } });
    renderApp(PATH);
    expect(await screen.findByText(/a remote API, so a run costs money/)).toBeInTheDocument();
  });

  test("checks the cut-offs before starting", async () => {
    const { started } = api();
    renderApp(PATH);
    await userEvent.clear(await screen.findByLabelText("Cut-offs (k)"));
    await userEvent.type(screen.getByLabelText("Cut-offs (k)"), "0, 5");
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Each k must be a whole number from 1 to 100.");
    expect(started).toEqual([]);
  });

  test("says when another run is in progress", async () => {
    api({
      start: () =>
        jsonResponse(
          {
            error: {
              code: "evaluation_busy",
              message: "an evaluation run is already in progress",
              request_id: "r3",
            },
          },
          409,
        ),
    });
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Run evaluation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Another evaluation is running on this server.",
    );
  });
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvalSetPage.test.tsx`
Expected: FAIL, there is no "Retrieval mode" field.

- [ ] **Step 3: Write the form**

Create `web/src/evaluation/RunForm.tsx`:

```tsx
import { useId, useState, type FormEvent } from "react";
import { useStartEvalRun } from "../api/evaluation";
import { useModels } from "../api/queries";
import type { ModelInfo, RetrievalModeValue } from "../api/types";
import { optionalNumber, parseKValues, toRunBody } from "../lib/evaluation";
import { parseFilters } from "../lib/playgroundParams";
import { RunStartError } from "./RunStartError";

function answersHint(generation: ModelInfo["generation"] | undefined, loaded: boolean): string {
  if (!loaded) {
    return "Checking the generation model…";
  }
  if (!generation) {
    return "Unavailable: the server has no generation model configured.";
  }
  const model = `${generation.provider}:${generation.model}`;
  return generation.remote
    ? `Generates one answer per question with ${model}, a remote API, so a run costs money.`
    : `Generates one answer per question with ${model}.`;
}

export function RunForm({ collection, setId }: { collection: string; setId: string }) {
  const id = useId();
  const models = useModels();
  const start = useStartEvalRun(collection, setId);
  const [mode, setMode] = useState("default");
  const [rerank, setRerank] = useState("default");
  const [candidateK, setCandidateK] = useState("");
  const [filtersText, setFiltersText] = useState("");
  const [kText, setKText] = useState("1, 5, 10");
  const [answers, setAnswers] = useState(false);
  const [topK, setTopK] = useState("");
  const [budget, setBudget] = useState("");
  const [temperature, setTemperature] = useState("");
  const [maxTokens, setMaxTokens] = useState("");
  const [error, setError] = useState<string | null>(null);
  const generation = models.data?.generation;
  const unavailable = models.isSuccess && !generation;

  function submit(event: FormEvent) {
    event.preventDefault();
    const k = parseKValues(kText);
    if (!k.values) {
      setError(k.error);
      return;
    }
    const parsed = parseFilters(filtersText);
    if (parsed.error) {
      setError(parsed.error);
      return;
    }
    setError(null);
    start.mutate(
      toRunBody({
        mode: mode === "default" ? null : (mode as RetrievalModeValue),
        rerank: rerank === "default" ? null : rerank === "on",
        candidateK: optionalNumber(candidateK),
        filters: parsed.filters,
        kValues: k.values,
        answers: answers && !unavailable,
        topK: optionalNumber(topK),
        budgetTokens: optionalNumber(budget),
        temperature: optionalNumber(temperature),
        maxTokens: optionalNumber(maxTokens),
      }),
    );
  }

  const field = (name: string) => `${id}-${name}`;
  return (
    <section aria-labelledby={field("title")}>
      <h2 id={field("title")}>Run evaluation</h2>
      <form className="form-grid" onSubmit={submit} noValidate>
        {/* Explicit htmlFor/id: a label wrapping a <select> would include the option texts in its
            accessible name. */}
        <label htmlFor={field("mode")}>Retrieval mode</label>
        <select id={field("mode")} value={mode} onChange={(event) => setMode(event.target.value)}>
          <option value="default">Server default</option>
          <option value="hybrid">Hybrid</option>
          <option value="dense">Dense</option>
          <option value="sparse">Sparse (BM25)</option>
        </select>
        <label htmlFor={field("rerank")}>Rerank</label>
        <select id={field("rerank")} value={rerank} onChange={(event) => setRerank(event.target.value)}>
          <option value="default">Server default</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </select>
        <label htmlFor={field("candidate-k")}>Candidates per retriever</label>
        <input
          id={field("candidate-k")}
          type="number"
          min={1}
          max={1000}
          placeholder="auto"
          value={candidateK}
          onChange={(event) => setCandidateK(event.target.value)}
        />
        <label htmlFor={field("k")}>Cut-offs (k)</label>
        <input
          id={field("k")}
          value={kText}
          aria-describedby={field("k-hint")}
          spellCheck={false}
          onChange={(event) => setKText(event.target.value)}
        />
        <p id={field("k-hint")} className="hint form-wide">
          1 to 6 whole numbers from 1 to 100, separated by commas. Metrics are computed at each.
        </p>
        <label htmlFor={field("filters")}>Metadata filters (JSON)</label>
        <textarea
          id={field("filters")}
          value={filtersText}
          placeholder='{"team": "net"}'
          spellCheck={false}
          onChange={(event) => setFiltersText(event.target.value)}
        />
        <div className="form-wide check-row">
          <input
            id={field("answers")}
            type="checkbox"
            checked={answers && !unavailable}
            disabled={unavailable || !models.isSuccess}
            aria-describedby={field("answers-hint")}
            onChange={(event) => setAnswers(event.target.checked)}
          />
          <label htmlFor={field("answers")}>Evaluate answers</label>
          <span id={field("answers-hint")} className="muted">
            {answersHint(generation, models.isSuccess)}
          </span>
        </div>
        {answers && !unavailable && (
          <fieldset>
            <legend>Answer options</legend>
            <label htmlFor={field("top-k")}>Chunks for the answer</label>
            <input
              id={field("top-k")}
              type="number"
              min={1}
              max={200}
              placeholder="auto"
              value={topK}
              onChange={(event) => setTopK(event.target.value)}
            />
            <label htmlFor={field("budget")}>Context budget (tokens)</label>
            <input
              id={field("budget")}
              type="number"
              min={64}
              max={200000}
              placeholder="auto"
              value={budget}
              onChange={(event) => setBudget(event.target.value)}
            />
            <label htmlFor={field("temperature")}>Temperature</label>
            <input
              id={field("temperature")}
              type="number"
              min={0}
              max={2}
              step={0.1}
              placeholder="auto"
              value={temperature}
              onChange={(event) => setTemperature(event.target.value)}
            />
            <label htmlFor={field("max-tokens")}>Answer token limit</label>
            <input
              id={field("max-tokens")}
              type="number"
              min={1}
              max={32768}
              placeholder="auto"
              value={maxTokens}
              onChange={(event) => setMaxTokens(event.target.value)}
            />
          </fieldset>
        )}
        <div className="form-wide">
          <button type="submit" className="primary" disabled={start.isPending}>
            Run evaluation
          </button>
        </div>
      </form>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {start.isError && <RunStartError error={start.error} />}
    </section>
  );
}
```

- [ ] **Step 4: Put it on the page**

In `web/src/pages/EvalSetPage.tsx`, add `import { RunForm } from "../evaluation/RunForm";` and render `<RunForm collection={collection} setId={setId} />` just before `<RunsTable … />`.

- [ ] **Step 5: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add web/src/evaluation/RunForm.tsx web/src/pages/EvalSetPage.tsx web/src/pages/EvalSetPage.test.tsx
git commit -m "Start evaluation runs from the console"
```

---
### Task 9: The Run screen: status, metrics, snapshot

**Files:**
- Create: `web/src/evaluation/RunSummary.tsx`, `web/src/pages/EvalRunPage.tsx`, `web/src/pages/EvalRunPage.test.tsx`
- Modify: `web/src/routes.tsx`

- [ ] **Step 1: Write the failing tests**

Create `web/src/pages/EvalRunPage.test.tsx`:

```ts
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalResultPage, EvalRun } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import {
  AGGREGATES,
  ANSWER_AGGREGATES,
  ANSWER_PARAMS,
  evalRun,
  RESULTS,
  resultPage,
  SET_DETAIL,
} from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/runs/run-1?collection=handbook";

function api(runs: EvalRun[] = [evalRun()], results: EvalResultPage = resultPage(RESULTS)) {
  let poll = 0;
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-1$/,
      () => jsonResponse(runs[Math.min(poll++, runs.length - 1)]),
    ],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/,
      () => jsonResponse(page(runs.slice(-1), null, 500)),
    ],
    ["GET", /^\/collections\/handbook\/eval-runs\/run-1\/results\?/, () => jsonResponse(results)],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs$/,
      () => jsonResponse(evalRun({ id: "run-2", status: "queued", processed: 0, aggregates: null }), 202),
    ],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-2$/,
      () => jsonResponse(evalRun({ id: "run-2", status: "running", processed: 0, aggregates: null })),
    ],
  ]);
}

describe("EvalRunPage", () => {
  test("shows retrieval metrics by cut-off, latency, the snapshot and parameters", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Run of smoke" })).toBeInTheDocument();
    const metrics = screen.getByRole("table", { name: "Retrieval metrics by cut-off" });
    expect(within(metrics).getByRole("row", { name: /nDCG/ })).toHaveTextContent("nDCG0.5000.6930.693");
    expect(within(metrics).getByRole("row", { name: /Recall/ })).toHaveTextContent("0.250");
    expect(screen.getByText("Means over 2 judged questions, from documents ranked by their best chunk.")).toBeInTheDocument();
    const latency = screen.getByRole("table", { name: "Latency by stage" });
    expect(within(latency).getByRole("row", { name: /Retrieval, total/ })).toHaveTextContent("13 ms");
    expect(screen.getByText("fastembed:BAAI/bge-small-en-v1.5")).toBeInTheDocument();
    expect(screen.getByText("hybrid · server rerank · k 1, 5, 10")).toBeInTheDocument();
    expect(screen.getByText("1 question failed and is left out of the aggregates.")).toBeInTheDocument();
  });

  test("explains a cancelled run and runs it again", async () => {
    api([evalRun({ status: "cancelled", processed: 1, errors: 0, aggregates: { ...AGGREGATES, partial: true, errors: 0 } })]);
    const { router } = renderApp(PATH);
    expect(await screen.findByText("Cancelled after 1 of 3 questions")).toBeInTheDocument();
    expect(screen.getByText("Aggregates cover the 1 question processed.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run again with the same parameters" }));
    await screen.findByText("Running: 0 of 3 questions");
    expect(router.state.location.pathname).toBe("/evaluation/runs/run-2");
  });

  test("a failed run says why", async () => {
    api([
      evalRun({
        status: "failed",
        errors: 3,
        error: { code: "generation_error", message: "the model timed out" },
        aggregates: { ...AGGREGATES, partial: true, judged: 0, errors: 3, retrieval: {} },
      }),
    ]);
    renderApp(PATH);
    expect(await screen.findByText("The run failed: the model timed out")).toBeInTheDocument();
    expect(screen.getByText(/so retrieval metrics were not computed/)).toBeInTheDocument();
  });

  test("answer runs show answer metrics", async () => {
    api([evalRun({ params: ANSWER_PARAMS, aggregates: { ...AGGREGATES, answers: ANSWER_AGGREGATES } })]);
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Answer metrics" });
    // "Contains answer" comes first; "Contains answer, when answered" also matches the pattern.
    expect(within(table).getAllByRole("row", { name: /^Contains answer/ })[0]).toHaveTextContent("1.000");
    expect(within(table).getByRole("row", { name: /False abstention rate/ })).toHaveTextContent("0.500");
    expect(within(table).getByRole("row", { name: /Correct abstention rate/ })).toHaveTextContent("–");
    expect(screen.getByText(/1 of 2 answerable questions have reference answers/)).toBeInTheDocument();
    expect(screen.getByText("chunks 5")).toBeInTheDocument();
  });

  test("an unknown run shows the server's error", async () => {
    mockApi([
      ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
      [
        "GET",
        /^\/collections\/handbook\/eval-runs\/run-1$/,
        () =>
          jsonResponse(
            { error: { code: "not_found", message: "evaluation run not found", request_id: "r" } },
            404,
          ),
      ],
    ]);
    renderApp(PATH);
    expect(await screen.findByRole("alert")).toHaveTextContent("evaluation run not found");
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Retrieval metrics by cut-off" });
    await expectNoAxeViolations(container);
  });
});
```

The `results` route is mocked already; Task 10 starts using it.

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvalRunPage.test.tsx`
Expected: FAIL, the route renders the not-found page.

- [ ] **Step 3: Write the summary components**

Create `web/src/evaluation/RunSummary.tsx`:

```tsx
import { useNavigate } from "react-router";
import { useCancelEvalRun, useStartEvalRun } from "../api/evaluation";
import type { EvalAggregates, EvalAnswerSummary, EvalRun, EvalRunParams, LatencySummary } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { StatusBadge } from "../components/StatusBadge";
import {
  ANSWER_METRICS,
  canRunAgain,
  evalLink,
  formatScore,
  isActive,
  metricLabel,
  paramSummary,
  plural,
  RETRIEVAL_LABELS,
  RETRIEVAL_METRICS,
  runStatusText,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatCount, formatMs } from "../lib/format";
import { RunStartError } from "./RunStartError";

function statusNotes(run: EvalRun): string[] {
  const notes: string[] = [];
  if (run.status === "interrupted") {
    notes.push("The server stopped while the run was in progress.");
  }
  if (run.status === "failed" && run.error) {
    notes.push(`The run failed: ${run.error.message}`);
  }
  if (run.aggregates?.partial) {
    notes.push(`Aggregates cover the ${plural(run.processed, "question")} processed.`);
  }
  if (!isActive(run.status) && run.errors > 0 && run.status !== "failed") {
    notes.push(
      `${plural(run.errors, "question")} failed and ${run.errors === 1 ? "is" : "are"} left out of the aggregates.`,
    );
  }
  return notes;
}

export function RunStatus({ collection, run }: { collection: string; run: EvalRun }) {
  const cancel = useCancelEvalRun(collection);
  const rerun = useStartEvalRun(collection, run.set_id);
  const navigate = useNavigate();
  const active = isActive(run.status);

  function runAgain() {
    rerun.mutate(
      { ...run.params },
      {
        onSuccess: (next) =>
          void navigate(evalLink(`/evaluation/runs/${encodeURIComponent(next.id)}`, collection)),
      },
    );
  }

  return (
    <section aria-labelledby="run-status-title">
      <h2 id="run-status-title" className="visually-hidden">
        Status
      </h2>
      <div className="run-progress" aria-live="polite">
        <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>
        <span>{runStatusText(run)}</span>
        {active && <progress max={run.total || 1} value={run.processed} aria-label="Run progress" />}
        {active && (
          <button type="button" disabled={cancel.isPending} onClick={() => cancel.mutate(run.id)}>
            Cancel run
          </button>
        )}
        {canRunAgain(run.status) && (
          <button type="button" disabled={rerun.isPending} onClick={runAgain}>
            Run again with the same parameters
          </button>
        )}
      </div>
      {statusNotes(run).map((note) => (
        <p key={note} className="muted">
          {note}
        </p>
      ))}
      {cancel.isError && <ErrorNotice error={cancel.error} />}
      {rerun.isError && <RunStartError error={rerun.error} />}
    </section>
  );
}

function MetricTable({ retrieval, kValues }: { retrieval: Record<string, number>; kValues: number[] }) {
  return (
    <table className="data-table metric-table">
      <caption className="visually-hidden">Retrieval metrics by cut-off</caption>
      <thead>
        <tr>
          <th scope="col">Metric</th>
          {kValues.map((k) => (
            <th key={k} scope="col" className="num">
              k = {k}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {RETRIEVAL_METRICS.map((metric) => (
          <tr key={metric}>
            <th scope="row">{RETRIEVAL_LABELS[metric]}</th>
            {kValues.map((k) => (
              <td key={k} className="num mono">
                {formatScore(retrieval[`${metric}@${k}`])}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ms(value: number | undefined): string {
  return value === undefined ? "–" : formatMs(value);
}

function LatencyTable({
  latency,
  generation,
}: {
  latency: Record<string, LatencySummary>;
  generation: LatencySummary | undefined;
}) {
  const total = latency.retrieval_total;
  const rows: Array<[string, LatencySummary]> = [
    ...(total ? [["Retrieval, total", total] as [string, LatencySummary]] : []),
    ...Object.entries(latency).filter(([name]) => name !== "retrieval_total"),
  ];
  if (generation && Object.keys(generation).length > 0) {
    rows.push(["Generation", generation]);
  }
  if (rows.length === 0) {
    return <p className="muted">No latency was recorded.</p>;
  }
  return (
    <table className="data-table metric-table">
      <caption className="visually-hidden">Latency by stage</caption>
      <thead>
        <tr>
          <th scope="col">Stage</th>
          <th scope="col" className="num">
            Mean
          </th>
          <th scope="col" className="num">
            p50
          </th>
          <th scope="col" className="num">
            p95
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, summary]) => (
          <tr key={name}>
            <th scope="row">{name}</th>
            <td className="num mono">{ms(summary.mean_ms)}</td>
            <td className="num mono">{ms(summary.p50_ms)}</td>
            <td className="num mono">{ms(summary.p95_ms)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AnswerMetrics({ summary }: { summary: EvalAnswerSummary }) {
  return (
    <section aria-labelledby="answers-title">
      <h2 id="answers-title">Answer metrics</h2>
      <p className="muted">
        {plural(summary.answers, "answer")}. {summary.scored_answers} of {summary.answerable}{" "}
        answerable questions have reference answers to score against. Tokens:{" "}
        {formatCount(summary.prompt_tokens)} prompt, {formatCount(summary.completion_tokens)} completion.
      </p>
      <table className="details-table">
        <caption className="visually-hidden">Answer metrics</caption>
        <tbody>
          {ANSWER_METRICS.map((name) => (
            <tr key={name}>
              <th scope="row">{metricLabel(name)}</th>
              <td className="mono">{formatScore(summary[name])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export function RunMetrics({ run, aggregates }: { run: EvalRun; aggregates: EvalAggregates }) {
  return (
    <>
      <section aria-labelledby="retrieval-title">
        <h2 id="retrieval-title">Retrieval metrics</h2>
        {aggregates.judged === 0 ? (
          <p className="muted">
            No processed question has judged documents, so retrieval metrics were not computed.
          </p>
        ) : (
          <>
            <p className="muted">
              Means over {plural(aggregates.judged, "judged question")}, from documents ranked by
              their best chunk.
            </p>
            <MetricTable retrieval={aggregates.retrieval} kValues={run.params.k_values} />
          </>
        )}
      </section>
      <section aria-labelledby="latency-title">
        <h2 id="latency-title">Latency</h2>
        <LatencyTable latency={aggregates.latency} generation={aggregates.answers?.generation_latency} />
      </section>
      {aggregates.answers && <AnswerMetrics summary={aggregates.answers} />}
    </>
  );
}

function answerOptions(p: EvalRunParams): string {
  const options: Array<[string, number | null]> = [
    ["chunks", p.top_k],
    ["context budget", p.budget_tokens],
    ["temperature", p.temperature],
    ["token limit", p.max_tokens],
  ];
  const set = options.filter(([, value]) => value !== null).map(([label, value]) => `${label} ${value}`);
  return set.length > 0 ? set.join(" · ") : "server defaults";
}

export function RunSetup({ run }: { run: EvalRun }) {
  const s = run.snapshot;
  const p = run.params;
  return (
    <section aria-labelledby="setup-title">
      <h2 id="setup-title">Snapshot and parameters</h2>
      {s ? (
        <dl className="meta-list">
          <dt>Collection revision</dt>
          <dd className="mono">{s.collection_revision}</dd>
          <dt>Documents</dt>
          <dd>{formatCount(s.documents)}</dd>
          <dt>Chunks</dt>
          <dd>{formatCount(s.chunks)}</dd>
          <dt>Embedding model</dt>
          <dd className="mono">
            {s.embedding.provider}:{s.embedding.model}
          </dd>
          <dt>Reranker</dt>
          <dd className="mono">{s.reranker ?? "none"}</dd>
          <dt>Generation model</dt>
          <dd className="mono">{s.generation ? `${s.generation.provider}:${s.generation.model}` : "none"}</dd>
          <dt>rag-engine</dt>
          <dd className="mono">{s.rag_engine}</dd>
        </dl>
      ) : (
        <p className="muted">The snapshot is taken when the run starts.</p>
      )}
      <dl className="meta-list">
        <dt>Parameters</dt>
        <dd>{paramSummary(p)}</dd>
        {p.filters && (
          <>
            <dt>Metadata filters</dt>
            <dd className="mono">{JSON.stringify(p.filters)}</dd>
          </>
        )}
        {p.answers && (
          <>
            <dt>Answer options</dt>
            <dd>{answerOptions(p)}</dd>
          </>
        )}
      </dl>
    </section>
  );
}
```

- [ ] **Step 4: Write the page and its route**

Create `web/src/pages/EvalRunPage.tsx`:

```tsx
import { Link, useParams } from "react-router";
import { useEvalRun, useEvalSet } from "../api/evaluation";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { RunMetrics, RunSetup, RunStatus } from "../evaluation/RunSummary";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink } from "../lib/evaluation";
import { formatDateTime } from "../lib/format";

function RunView({ collection, runId }: { collection: string; runId: string }) {
  const run = useEvalRun(collection, runId);
  const set = useEvalSet(collection, run.data?.set_id ?? "", run.isSuccess);
  const setName = set.data?.name;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb">
      <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
      {run.data && (
        <>
          {" / "}
          <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(run.data.set_id)}`, collection)}>
            {setName ?? "Set"}
          </Link>
        </>
      )}
    </nav>
  );
  if (run.isPending) {
    return (
      <>
        {crumbs}
        <Skeleton rows={6} />
      </>
    );
  }
  if (run.isError) {
    return (
      <>
        {crumbs}
        <ErrorNotice error={run.error} onRetry={() => void run.refetch()} />
      </>
    );
  }
  const data = run.data;
  return (
    <>
      {crumbs}
      <div className="page-header">
        <h1>Run of {setName ?? "the set"}</h1>
        <span className="page-summary">{formatDateTime(data.created_at)}</span>
      </div>
      <RunStatus collection={collection} run={data} />
      {data.aggregates && <RunMetrics run={data} aggregates={data.aggregates} />}
      <RunSetup run={data} />
    </>
  );
}

export function EvalRunPage() {
  const { runId = "" } = useParams();
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation run" />;
  }
  return <RunView collection={collection} runId={runId} />;
}
```

`RunView` is keyed by the route parameter only through `useParams`; navigating from one run to another (Run again) changes `runId`, and `useEvalRun` switches to the new query key, so no remount is needed.

In `web/src/routes.tsx`, add `import { EvalRunPage } from "./pages/EvalRunPage";` and, after the set route, `{ path: "evaluation/runs/:runId", element: <EvalRunPage /> },`.

- [ ] **Step 5: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add web/src/evaluation/RunSummary.tsx web/src/pages/EvalRunPage.tsx web/src/pages/EvalRunPage.test.tsx web/src/routes.tsx
git commit -m "Show an evaluation run's metrics, snapshot and status in the console"
```

---

### Task 10: Per-question results

**Files:**
- Create: `web/src/evaluation/ResultsSection.tsx`, `web/src/evaluation/QuestionDetail.tsx`
- Modify: `web/src/pages/EvalRunPage.tsx`, `web/src/pages/EvalRunPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

In `web/src/pages/EvalRunPage.test.tsx`, add `ANSWER_RESULT` to the import from `../test/evalFixtures`, then add inside the `describe` block:

```ts
  test("lists questions weakest first, with failed questions last", async () => {
    const { requests } = api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Per-question results" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("What does ETIMEDOUT mean?");
    expect(rows[1]).toHaveTextContent("0.387");
    expect(rows[1]).toHaveTextContent("0.500");
    expect(rows[2]).toHaveTextContent("What does ECONNRESET mean?");
    expect(rows[3]).toHaveTextContent("Failed");
    expect(rows[3]).toHaveTextContent("retrieval_error");
    expect(screen.getByText("Weakest first by nDCG@10; failed questions last.")).toBeInTheDocument();
    const url = requests.find((r) => r.url.includes("/results?"))?.url ?? "";
    expect(url).toContain("sort=ndcg%4010");
    expect(url).toContain("limit=50");
  });

  test("a question's details show its documents and open the Playground", async () => {
    api();
    renderApp(PATH);
    await userEvent.click(
      await screen.findByRole("button", { name: "Details for What does ETIMEDOUT mean?" }),
    );
    const ranked = within(screen.getByRole("list", { name: "Ranked documents" })).getAllByRole("listitem");
    expect(ranked[0]).toHaveTextContent("Errors");
    expect(ranked[0]).not.toHaveTextContent("Relevant");
    expect(ranked[1]).toHaveTextContent("Timeouts");
    expect(ranked[1]).toHaveTextContent("Relevant");
    expect(screen.getByText(/Missing from the collection, still counted as relevant: gone\.md/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open in Playground" })).toHaveAttribute(
      "href",
      "/playground?collection=handbook&question=What+does+ETIMEDOUT+mean%3F&kind=retrieval&mode=hybrid&top_k=10",
    );
  });

  test("filters to failed questions", async () => {
    const { requests } = api();
    renderApp(PATH);
    await userEvent.click(await screen.findByLabelText("Only failed questions (1)"));
    await screen.findByRole("table", { name: "Per-question results" });
    expect(requests.some((r) => r.url.includes("filter=errors"))).toBe(true);
  });

  test("answer runs show each answer with its citations", async () => {
    api(
      [evalRun({ params: ANSWER_PARAMS, errors: 0, aggregates: { ...AGGREGATES, errors: 0, answers: ANSWER_AGGREGATES } })],
      resultPage([ANSWER_RESULT]),
    );
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Per-question results" });
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Answered");
    await userEvent.click(within(table).getByRole("button", { name: "Details for What does ECONNRESET mean?" }));
    expect(screen.getByText("The peer reset the connection [1].")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Citations" })).getByRole("listitem")).toHaveTextContent(
      "[1] errors.md · support 0.90",
    );
    expect(screen.getByText("Reference answers: the peer reset the connection")).toBeInTheDocument();
  });

  test("results wait for the run to end", async () => {
    const { requests } = api([evalRun({ status: "running", processed: 1, aggregates: null }), evalRun()]);
    renderApp(PATH);
    expect(await screen.findByText("Per-question results appear when the run ends.")).toBeInTheDocument();
    expect(requests.some((r) => r.url.includes("/results?"))).toBe(false);
    expect(
      await screen.findByRole("table", { name: "Per-question results" }, { timeout: 4000 }),
    ).toBeInTheDocument();
  });

  test("pages through many results", async () => {
    const { requests } = api([evalRun()], resultPage(RESULTS, 120, 50));
    renderApp(PATH);
    expect(await screen.findByText("Showing 1–3 of 120")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("Showing 51–53 of 120");
    expect(requests.some((r) => r.url.includes("offset=50"))).toBe(true);
  });

  test("has no accessibility violations with a question expanded", async () => {
    api();
    const { container } = renderApp(PATH);
    await userEvent.click(
      await screen.findByRole("button", { name: "Details for What does ETIMEDOUT mean?" }),
    );
    await expectNoAxeViolations(container);
  });
```

The mocked results page always returns the same three items, so after "Next page" the pager reads 51–53.

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvalRunPage.test.tsx`
Expected: FAIL, there is no "Per-question results" table.

- [ ] **Step 3: Write the question detail**

Create `web/src/evaluation/QuestionDetail.tsx`:

```tsx
import { Link } from "react-router";
import type { AnswerStatus, EvalAnswerRecord, EvalItem, EvalResult, EvalRun } from "../api/types";
import { StatusBadge, type Tone } from "../components/StatusBadge";
import { isErrorResult, playgroundParamsFor } from "../lib/evaluation";
import { playgroundSearch } from "../lib/playgroundParams";

const ANSWER_STATUS: Record<AnswerStatus, [Tone, string]> = {
  answered: ["success", "Answered"],
  unsupported: ["warning", "Unsupported"],
  abstained: ["neutral", "Abstained"],
};

export function AnswerBadge({ status }: { status: AnswerStatus }) {
  const [tone, label] = ANSWER_STATUS[status];
  return <StatusBadge tone={tone}>{label}</StatusBadge>;
}

function AnswerDetail({ answer, item }: { answer: EvalAnswerRecord; item: EvalItem | undefined }) {
  return (
    <>
      <h3>Answer</h3>
      <p>
        <AnswerBadge status={answer.status} />
      </p>
      <p className="answer-text">{answer.text}</p>
      {answer.citations.length > 0 && (
        <ul aria-label="Citations">
          {answer.citations.map((c) => (
            <li key={c.marker}>
              [{c.marker}] <span className="mono">{c.source_key ?? "a deleted document"}</span>
              {c.lexical_support !== null && <> · support {c.lexical_support.toFixed(2)}</>}
            </li>
          ))}
        </ul>
      )}
      {item && item.answers.length > 0 && (
        <p className="muted">Reference answers: {item.answers.join(" | ")}</p>
      )}
    </>
  );
}

export function QuestionDetail({
  result,
  item,
  run,
  collection,
}: {
  result: EvalResult;
  item: EvalItem | undefined;
  run: EvalRun;
  collection: string;
}) {
  const link = item
    ? `/playground${playgroundSearch(playgroundParamsFor(item.question, collection, run.params))}`
    : null;
  const playground = link && (
    <p>
      <Link to={link}>Open in Playground</Link>
    </p>
  );
  if (isErrorResult(result)) {
    return (
      <div className="result-detail">
        <p>
          The question failed with <code className="mono">{result.error.code}</code>: {result.error.message}
        </p>
        {playground}
      </div>
    );
  }
  const relevant = item?.relevant ?? {};
  return (
    <div className="result-detail">
      {item && !item.answerable && (
        <p className="muted">This question is marked unanswerable: the right outcome is an abstention.</p>
      )}
      <h3>Ranked documents</h3>
      {result.ranked_documents.length === 0 ? (
        <p className="muted">No documents came back.</p>
      ) : (
        <ol className="ranked-list" aria-label="Ranked documents">
          {result.ranked_documents.map((doc) => {
            const grade = relevant[doc.source_key];
            return (
              <li key={doc.document_id}>
                {doc.title} <span className="mono">{doc.source_key}</span>{" "}
                <span className="mono muted">
                  {doc.score.toFixed(3)} {doc.score_kind}
                </span>
                {grade !== undefined && (
                  <>
                    {" "}
                    <StatusBadge tone="success">{grade === 1 ? "Relevant" : `Relevant, grade ${grade}`}</StatusBadge>
                  </>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {result.missing_documents.length > 0 && (
        <p className="notice notice-warning">
          Missing from the collection, still counted as relevant: {result.missing_documents.join(", ")}
        </p>
      )}
      {result.answer && <AnswerDetail answer={result.answer} item={item} />}
      {playground}
    </div>
  );
}
```

- [ ] **Step 4: Write the results section**

Create `web/src/evaluation/ResultsSection.tsx`:

```tsx
import { useId, useState } from "react";
import { RESULTS_PAGE_SIZE, useEvalResults } from "../api/evaluation";
import type { EvalItem, EvalResult, EvalRun } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { formatScore, isActive, isErrorResult, maxK, metricLabel } from "../lib/evaluation";
import { formatMs } from "../lib/format";
import { AnswerBadge, QuestionDetail } from "./QuestionDetail";

function ResultRow({
  result,
  item,
  run,
  collection,
  columns,
}: {
  result: EvalResult;
  item: EvalItem | undefined;
  run: EvalRun;
  collection: string;
  columns: number;
}) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const question = item?.question ?? result.item_id;
  const k = maxK(run.params);
  return (
    <>
      <tr>
        <td>{question}</td>
        {isErrorResult(result) ? (
          <td colSpan={columns - 2}>
            <StatusBadge tone="danger">Failed</StatusBadge> <code className="mono">{result.error.code}</code>{" "}
            {result.error.message}
          </td>
        ) : (
          <>
            <td className="num mono">{formatScore(result.metrics?.[`ndcg@${k}`])}</td>
            <td className="num mono">{formatScore(result.metrics?.[`recall@${k}`])}</td>
            <td className="num">{result.first_relevant_rank ?? "–"}</td>
            {run.params.answers && (
              <>
                <td>{result.answer ? <AnswerBadge status={result.answer.status} /> : "–"}</td>
                <td className="num mono">{formatScore(result.answer?.contains_answer)}</td>
              </>
            )}
            <td className="num">{formatMs(result.retrieval_latency_ms)}</td>
          </>
        )}
        <td>
          <button
            type="button"
            className="ghost"
            aria-expanded={open}
            aria-controls={open ? detailId : undefined}
            onClick={() => setOpen((value) => !value)}
          >
            {open ? "Hide" : "Details"}
            <span className="visually-hidden"> for {question}</span>
          </button>
        </td>
      </tr>
      {open && (
        <tr id={detailId}>
          <td colSpan={columns}>
            <QuestionDetail result={result} item={item} run={run} collection={collection} />
          </td>
        </tr>
      )}
    </>
  );
}

export function ResultsSection({
  collection,
  run,
  items,
}: {
  collection: string;
  run: EvalRun;
  items: EvalItem[];
}) {
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const k = maxK(run.params);
  const ended = !isActive(run.status);
  const sort = (run.aggregates?.judged ?? 0) > 0 ? `ndcg@${k}` : "position";
  const results = useEvalResults(collection, run.id, {
    sort,
    errorsOnly,
    offset,
    enabled: ended && run.processed > 0,
  });
  const answers = run.params.answers;
  const columns = answers ? 8 : 6;

  let body;
  if (!ended) {
    body = <p className="muted">Per-question results appear when the run ends.</p>;
  } else if (run.processed === 0) {
    body = <p className="muted">The run ended before any question was processed.</p>;
  } else if (results.isPending) {
    body = <Skeleton rows={5} />;
  } else if (results.isError) {
    body = <ErrorNotice error={results.error} onRetry={() => void results.refetch()} />;
  } else {
    const page = results.data;
    body = (
      <>
        <table className="data-table">
          <caption className="visually-hidden">Per-question results</caption>
          <thead>
            <tr>
              <th scope="col">Question</th>
              <th scope="col" className="num">
                {metricLabel(`ndcg@${k}`)}
              </th>
              <th scope="col" className="num">
                {metricLabel(`recall@${k}`)}
              </th>
              <th scope="col" className="num">
                First relevant
              </th>
              {answers && (
                <>
                  <th scope="col">Answer</th>
                  <th scope="col" className="num">
                    Contains answer
                  </th>
                </>
              )}
              <th scope="col" className="num">
                Latency
              </th>
              <th scope="col">
                <span className="visually-hidden">Details</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {page.items.map((result) => (
              <ResultRow
                key={result.position}
                result={result}
                item={items[result.position]}
                run={run}
                collection={collection}
                columns={columns}
              />
            ))}
          </tbody>
        </table>
        {(page.next_offset !== null || offset > 0) && (
          <div className="pager">
            <span>
              Showing {offset + 1}–{offset + page.items.length} of {page.total}
            </span>
            <button
              type="button"
              aria-label="Previous page"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - RESULTS_PAGE_SIZE))}
            >
              Previous
            </button>
            <button
              type="button"
              aria-label="Next page"
              disabled={page.next_offset === null}
              onClick={() => setOffset(page.next_offset ?? offset)}
            >
              Next
            </button>
          </div>
        )}
      </>
    );
  }

  return (
    <section aria-labelledby="results-title">
      <h2 id="results-title">Questions</h2>
      {ended && run.processed > 0 && (
        <div className="table-actions">
          <span className="muted">
            {sort === "position"
              ? "In set order."
              : `Weakest first by ${metricLabel(sort)}; failed questions last.`}
          </span>
          <label className="check-row">
            <input
              type="checkbox"
              checked={errorsOnly}
              disabled={run.errors === 0}
              onChange={(event) => {
                setErrorsOnly(event.target.checked);
                setOffset(0);
              }}
            />
            Only failed questions ({run.errors})
          </label>
        </div>
      )}
      {body}
    </section>
  );
}
```

- [ ] **Step 5: Put it on the page**

In `web/src/pages/EvalRunPage.tsx`, add `import { ResultsSection } from "../evaluation/ResultsSection";` and render, after `<RunSetup run={data} />`:

```tsx
      <ResultsSection collection={collection} run={data} items={set.data?.items ?? []} />
```

- [ ] **Step 6: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add web/src/evaluation/ResultsSection.tsx web/src/evaluation/QuestionDetail.tsx web/src/pages/EvalRunPage.tsx web/src/pages/EvalRunPage.test.tsx
git commit -m "List an evaluation run's questions, weakest first, with their details"
```

---

### Task 11: The Compare screen

**Files:**
- Create: `web/src/evaluation/CompareSections.tsx`, `web/src/pages/EvalComparePage.tsx`, `web/src/pages/EvalComparePage.test.tsx`
- Modify: `web/src/routes.tsx`

- [ ] **Step 1: Write the failing tests**

Create `web/src/pages/EvalComparePage.test.tsx`:

```ts
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { COMPARISON, evalRun, PARAMS, SET_DETAIL } from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/compare?collection=handbook&base=run-1&candidate=run-2";

function api(comparison: unknown = COMPARISON, status = 200) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook\/eval-runs\/compare\?/, () => jsonResponse(comparison, status)],
    ["GET", /^\/collections\/handbook\/eval-runs\/run-1$/, () => jsonResponse(evalRun())],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-2$/,
      () =>
        jsonResponse(
          evalRun({ id: "run-2", created_at: "2026-12-01T11:00:00Z", params: { ...PARAMS, mode: "sparse" } }),
        ),
    ],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/, () => jsonResponse(page([], null, 500))],
  ]);
}

describe("EvalComparePage", () => {
  test("states each metric's change with a sign and a word", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Metric changes" });
    const ndcg = within(table).getByRole("row", { name: /nDCG@10/ });
    expect(ndcg).toHaveTextContent("0.693");
    expect(ndcg).toHaveTextContent("0.500");
    expect(ndcg).toHaveTextContent("−0.193 worse");
    expect(within(table).getByRole("row", { name: /Recall@10/ })).toHaveTextContent("0.000 no change");
    expect(within(table).getByRole("row", { name: /Retrieval latency p50/ })).toHaveTextContent(
      "−2.1 ms better",
    );
  });

  test("lists what changed between the runs", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Snapshot and parameter changes" });
    expect(within(table).getByRole("row", { name: /Collection revision/ })).toHaveTextContent("Snapshot");
    expect(within(table).getByRole("row", { name: /Collection revision/ })).toHaveTextContent("45");
    expect(within(table).getByRole("row", { name: /Retrieval mode/ })).toHaveTextContent("hybridsparse");
  });

  test("groups the questions", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { name: "Questions by nDCG@10" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Regressed (1)" })).toBeInTheDocument();
    const regressed = screen.getByRole("table", { name: "Regressed questions" });
    expect(within(regressed).getByRole("row", { name: /ETIMEDOUT/ })).toHaveTextContent("−0.387");
    expect(screen.getByRole("heading", { name: "Improved (0)" })).toBeInTheDocument();
    expect(screen.getByText("Unchanged (1)")).toBeInTheDocument();
    const failed = screen.getByRole("table", { name: "Questions that failed" });
    const row = within(failed).getByRole("row", { name: /wifi/ });
    expect(row).toHaveTextContent("ok");
    expect(row).toHaveTextContent("retrieval_error: the vector store did not answer");
  });

  test("classifies questions by another metric", async () => {
    const { requests } = api();
    const { router } = renderApp(PATH);
    const select = await screen.findByLabelText("Classify questions by");
    await waitFor(() => expect(within(select).getAllByRole("option").length).toBeGreaterThan(1));
    await userEvent.selectOptions(select, "recall@10");
    expect(router.state.location.search).toContain("metric=recall%4010");
    await waitFor(() => expect(requests.some((r) => r.url.includes("metric=recall%4010"))).toBe(true));
  });

  test("says when runs stopped early or questions were not scored", async () => {
    api({ ...COMPARISON, partial: { base: true, candidate: false }, skipped: 1, unscored: 2 });
    renderApp(PATH);
    expect(
      await screen.findByText("The base run stopped early; its aggregates cover only part of the set."),
    ).toBeInTheDocument();
    expect(screen.getByText("1 question was not compared because a run stopped before reaching it.")).toBeInTheDocument();
    expect(screen.getByText("2 questions have no nDCG@10 in one of the runs.")).toBeInTheDocument();
  });

  test("asks for two runs when they are missing from the link", async () => {
    api();
    renderApp("/evaluation/compare?collection=handbook&base=run-1");
    expect(await screen.findByRole("region", { name: "Choose two runs" })).toBeInTheDocument();
  });

  test("shows why the server refused the comparison", async () => {
    api(
      { error: { code: "invalid_input", message: "run run-2 has not finished", request_id: "r" } },
      400,
    );
    renderApp(PATH);
    expect(await screen.findByRole("alert")).toHaveTextContent("run run-2 has not finished");
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Metric changes" });
    await expectNoAxeViolations(container);
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/pages/EvalComparePage.test.tsx`
Expected: FAIL, the route renders the not-found page.

- [ ] **Step 3: Write the sections**

Create `web/src/evaluation/CompareSections.tsx`:

```tsx
import type { ComparedQuestion, ErroredQuestion, EvalComparison, EvalError } from "../api/types";
import {
  direction,
  DIRECTION_TEXT,
  fieldLabel,
  formatDelta,
  formatField,
  formatScore,
  isLatencyMetric,
  metricLabel,
  plural,
} from "../lib/evaluation";
import { formatMs } from "../lib/format";

function notes(c: EvalComparison): string[] {
  const list: string[] = [];
  if (c.partial.base) {
    list.push("The base run stopped early; its aggregates cover only part of the set.");
  }
  if (c.partial.candidate) {
    list.push("The candidate run stopped early; its aggregates cover only part of the set.");
  }
  if (c.skipped > 0) {
    const one = c.skipped === 1;
    list.push(
      `${plural(c.skipped, "question")} ${one ? "was" : "were"} not compared because a run stopped before reaching ${one ? "it" : "them"}.`,
    );
  }
  if (c.unscored > 0) {
    list.push(
      `${plural(c.unscored, "question")} ${c.unscored === 1 ? "has" : "have"} no ${metricLabel(c.metric)} in one of the runs.`,
    );
  }
  return list;
}

function MetricChanges({ c }: { c: EvalComparison }) {
  return (
    <section aria-labelledby="metric-changes-title">
      <h2 id="metric-changes-title">Metrics</h2>
      {c.metrics.length === 0 ? (
        <p className="muted">The runs have no aggregate metric in common.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Metric changes</caption>
          <thead>
            <tr>
              <th scope="col">Metric</th>
              <th scope="col" className="num">
                Base
              </th>
              <th scope="col" className="num">
                Candidate
              </th>
              <th scope="col">Change</th>
            </tr>
          </thead>
          <tbody>
            {c.metrics.map((m) => {
              const latency = isLatencyMetric(m.name);
              const dir = direction(m.difference, m.higher_is_better, latency);
              const show = (value: number) => (latency ? formatMs(value) : formatScore(value));
              return (
                <tr key={m.name}>
                  <th scope="row">{metricLabel(m.name)}</th>
                  <td className="num mono">{show(m.base)}</td>
                  <td className="num mono">{show(m.candidate)}</td>
                  <td>
                    <span className={`mono delta-${dir}`}>
                      {formatDelta(m.difference, latency)} {DIRECTION_TEXT[dir]}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function FieldChanges({ c }: { c: EvalComparison }) {
  const rows = [
    ...c.snapshot_changes.map((change) => ({ kind: "Snapshot", change })),
    ...c.parameter_changes.map((change) => ({ kind: "Parameter", change })),
  ];
  return (
    <section aria-labelledby="field-changes-title">
      <h2 id="field-changes-title">What changed</h2>
      {rows.length === 0 ? (
        <p className="muted">Same collection revision, models and parameters.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Snapshot and parameter changes</caption>
          <thead>
            <tr>
              <th scope="col">Kind</th>
              <th scope="col">Field</th>
              <th scope="col">Base</th>
              <th scope="col">Candidate</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ kind, change }) => (
              <tr key={`${kind}-${change.field}`}>
                <td>{kind}</td>
                <th scope="row">{fieldLabel(change.field)}</th>
                <td className="mono">{formatField(change.base)}</td>
                <td className="mono">{formatField(change.candidate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function QuestionTable({ title, rows }: { title: string; rows: ComparedQuestion[] }) {
  if (rows.length === 0) {
    return <p className="muted">None.</p>;
  }
  return (
    <table className="data-table">
      <caption className="visually-hidden">{title} questions</caption>
      <thead>
        <tr>
          <th scope="col">Question</th>
          <th scope="col" className="num">
            Base
          </th>
          <th scope="col" className="num">
            Candidate
          </th>
          <th scope="col" className="num">
            Change
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.position}>
            <td>{row.question}</td>
            <td className="num mono">{formatScore(row.base)}</td>
            <td className="num mono">{formatScore(row.candidate)}</td>
            <td className="num mono">{formatDelta(row.difference)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function errorText(error: EvalError | null): string {
  return error ? `${error.code}: ${error.message}` : "ok";
}

function ErrorTable({ rows }: { rows: ErroredQuestion[] }) {
  return (
    <>
      <h3>Failed in either run ({rows.length})</h3>
      {rows.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Questions that failed</caption>
          <thead>
            <tr>
              <th scope="col">Question</th>
              <th scope="col">Base</th>
              <th scope="col">Candidate</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.position}>
                <td>{row.question}</td>
                <td>{errorText(row.base_error)}</td>
                <td>{errorText(row.candidate_error)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function CompareSections({ comparison: c }: { comparison: EvalComparison }) {
  const q = c.questions;
  const list = notes(c);
  return (
    <>
      {list.length > 0 && (
        <div className="notice notice-warning">
          {list.map((note) => (
            <p key={note} className="notice-meta">
              {note}
            </p>
          ))}
        </div>
      )}
      <MetricChanges c={c} />
      <FieldChanges c={c} />
      <section aria-labelledby="question-changes-title">
        <h2 id="question-changes-title">Questions by {metricLabel(c.metric)}</h2>
        <h3>Regressed ({q.regressed.length})</h3>
        <QuestionTable title="Regressed" rows={q.regressed} />
        <h3>Improved ({q.improved.length})</h3>
        <QuestionTable title="Improved" rows={q.improved} />
        <details className="collapsible">
          <summary>Unchanged ({q.unchanged.length})</summary>
          <QuestionTable title="Unchanged" rows={q.unchanged} />
        </details>
        <ErrorTable rows={q.errors} />
      </section>
    </>
  );
}
```

- [ ] **Step 4: Write the page and its route**

Create `web/src/pages/EvalComparePage.tsx`:

```tsx
import { Link, useSearchParams } from "react-router";
import { useEvalComparison, useEvalRun, useEvalSet } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { CompareSections } from "../evaluation/CompareSections";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink, metricLabel, paramSummary, sharedQuestionMetrics } from "../lib/evaluation";
import { formatDateTime } from "../lib/format";

function RunRef({ collection, id, run }: { collection: string; id: string; run: EvalRun | undefined }) {
  return (
    <Link to={evalLink(`/evaluation/runs/${encodeURIComponent(id)}`, collection)}>
      {run ? `${formatDateTime(run.created_at)} (${paramSummary(run.params)})` : id}
    </Link>
  );
}

function CompareView({
  collection,
  baseId,
  candidateId,
  metric,
}: {
  collection: string;
  baseId: string;
  candidateId: string;
  metric: string | null;
}) {
  const [, setParams] = useSearchParams();
  const comparison = useEvalComparison(collection, baseId, candidateId, metric);
  const base = useEvalRun(collection, baseId);
  const candidate = useEvalRun(collection, candidateId);
  const set = useEvalSet(collection, base.data?.set_id ?? "", base.isSuccess);
  const options = base.data && candidate.data ? sharedQuestionMetrics(base.data.params, candidate.data.params) : [];
  const current = comparison.data?.metric ?? metric ?? "";
  if (current && !options.includes(current)) {
    options.unshift(current);
  }

  function chooseMetric(value: string) {
    setParams((params) => {
      const next = new URLSearchParams(params);
      next.set("metric", value);
      return next;
    });
  }

  let body;
  if (comparison.isPending) {
    body = <Skeleton rows={6} />;
  } else if (comparison.isError) {
    body = <ErrorNotice error={comparison.error} onRetry={() => void comparison.refetch()} />;
  } else {
    body = <CompareSections comparison={comparison.data} />;
  }

  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
        {set.data && (
          <>
            {" / "}
            <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.data.id)}`, collection)}>
              {set.data.name}
            </Link>
          </>
        )}
      </nav>
      <div className="page-header">
        <h1>Compare runs</h1>
      </div>
      <dl className="meta-list">
        <dt>Base</dt>
        <dd>
          <RunRef collection={collection} id={baseId} run={base.data} />
        </dd>
        <dt>Candidate</dt>
        <dd>
          <RunRef collection={collection} id={candidateId} run={candidate.data} />
        </dd>
      </dl>
      {options.length > 0 && (
        <p className="check-row">
          <label htmlFor="compare-metric">Classify questions by</label>
          <select id="compare-metric" value={current} onChange={(event) => chooseMetric(event.target.value)}>
            {options.map((name) => (
              <option key={name} value={name}>
                {metricLabel(name)}
              </option>
            ))}
          </select>
        </p>
      )}
      {body}
    </>
  );
}

export function EvalComparePage() {
  const [collection] = useCollectionParam();
  const [params] = useSearchParams();
  const base = params.get("base");
  const candidate = params.get("candidate");
  if (!collection) {
    return <NeedCollection title="Compare runs" />;
  }
  if (!base || !candidate) {
    return (
      <>
        <h1>Compare runs</h1>
        <EmptyState title="Choose two runs">
          Open an evaluation set, select two finished runs and choose Compare.
        </EmptyState>
      </>
    );
  }
  return (
    <CompareView collection={collection} baseId={base} candidateId={candidate} metric={params.get("metric")} />
  );
}
```

In `web/src/routes.tsx`, add `import { EvalComparePage } from "./pages/EvalComparePage";` and, after the run route, `{ path: "evaluation/compare", element: <EvalComparePage /> },`.

- [ ] **Step 5: Run the checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: PASS. In the "groups the questions" test the Unchanged table sits in a closed `<details>`; the test only checks its summary.

- [ ] **Step 6: Commit**

```bash
git add web/src/evaluation/CompareSections.tsx web/src/pages/EvalComparePage.tsx web/src/pages/EvalComparePage.test.tsx web/src/routes.tsx
git commit -m "Compare two evaluation runs in the console"
```

---

### Task 12: End-to-end test

**Files:**
- Create: `web/e2e/evaluation.spec.ts`

- [ ] **Step 1: Write the test**

Create `web/e2e/evaluation.spec.ts`:

```ts
import { expect, test } from "@playwright/test";
import { collectErrors } from "./helpers";

const DOCS: Record<string, string> = {
  "errors.md": "# Errors\n\nECONNRESET means the peer reset the TCP connection.\n",
  "timeouts.md": "# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n",
};

const SET = [
  { id: "reset", question: "What does ECONNRESET mean?", relevant: ["errors.md"] },
  { id: "timeout", question: "What does ETIMEDOUT mean?", relevant: { "timeouts.md": 1, "gone.md": 2 } },
]
  .map((item) => JSON.stringify(item))
  .join("\n");

test("upload a set, run it twice, read a run's results and compare the runs", async ({ page, request }) => {
  test.setTimeout(90_000);
  const errors = collectErrors(page);
  const name = `ev-${Date.now()}`;
  expect((await request.post("/api/v1/collections", { data: { name } })).status()).toBe(201);
  for (const [file, text] of Object.entries(DOCS)) {
    const upload = await request.post("/api/v1/ingestion?wait=true", {
      multipart: {
        collection: name,
        files: { name: file, mimeType: "text/markdown", buffer: Buffer.from(text) },
      },
    });
    expect(upload.status()).toBe(200);
  }

  await page.goto(`/ui/evaluation?collection=${name}`);
  await page.getByLabel("Name", { exact: true }).fill("smoke");
  await page.getByLabel("File", { exact: true }).setInputFiles({
    name: "smoke.jsonl",
    mimeType: "application/jsonl",
    buffer: Buffer.from(SET),
  });
  await page.getByRole("button", { name: "Upload set" }).click();
  const uploaded = page.getByRole("status").filter({ hasText: "Uploaded" });
  await expect(uploaded).toContainText("Uploaded smoke with 2 questions.");
  await expect(uploaded).toContainText("gone.md");
  await uploaded.getByRole("link", { name: "smoke" }).click();

  const runs = page.getByRole("table", { name: "Runs" });
  await page.getByLabel("Retrieval mode").selectOption("sparse");
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await expect(runs.getByText("Completed", { exact: true })).toHaveCount(1, { timeout: 30_000 });
  await page.getByLabel("Retrieval mode").selectOption("dense");
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await expect(runs.getByText("Completed", { exact: true })).toHaveCount(2, { timeout: 30_000 });

  await runs.getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Run of smoke" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Retrieval metrics by cut-off" })).toBeVisible();
  const questions = page.getByRole("table", { name: "Per-question results" });
  await expect(questions.getByRole("row")).toHaveCount(3);
  await questions.getByRole("button", { name: "Details for What does ETIMEDOUT mean?" }).click();
  await expect(page.getByRole("list", { name: "Ranked documents" })).toContainText("Timeouts");
  await expect(page.getByRole("link", { name: "Open in Playground" })).toHaveAttribute(
    "href",
    /\/ui\/playground\?collection=.*question=What\+does\+ETIMEDOUT\+mean%3F&kind=retrieval&mode=dense/,
  );

  await page.goBack();
  const boxes = page.getByRole("table", { name: "Runs" }).getByRole("checkbox");
  await boxes.nth(0).check();
  await boxes.nth(1).check();
  await page.getByRole("button", { name: "Compare" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Compare runs" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Metric changes" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Snapshot and parameter changes" })).toContainText(
    "Retrieval mode",
  );

  await request.delete(`/api/v1/collections/${name}`);
  expect(errors).toEqual([]);
});
```

The router's `basename` is `/ui`, so links in the built console carry the `/ui` prefix.

- [ ] **Step 2: Build and run it**

Run from `web/`: `npm run build && npm run e2e`
Expected: every end-to-end test passes, including the earlier console and playground tests. Locally on Windows without Playwright's Chromium, set `E2E_BROWSER_CHANNEL=msedge`, and set `E2E_SERVER_COMMAND` to start `tests/e2e/serve_console.py` with the checkout's `.venv` Python (backslash paths), as for the earlier plans.

- [ ] **Step 3: Commit**

```bash
git add web/e2e/evaluation.spec.ts
git commit -m "Test live evaluation in the console end to end"
```

---

### Task 13: Documentation and final verification

**Files:**
- Modify: `README.md`, `CHANGELOG.md`, `docs/guides/evaluation.md`, `docs/superpowers/specs/2026-12-01-live-evaluation-design.md`

- [ ] **Step 1: README**

In `README.md`, replace the paragraph that starts "`rag-engine serve` also serves a web console" with:

```markdown
`rag-engine serve` also serves a web console at <http://127.0.0.1:8000/ui/> when it is built into
the package (release wheels and the Docker image include it). It manages collections and documents,
uploads files, and has a playground that streams answers, links each citation to the highlighted
passage and shows the retrieval trace. Its evaluation screens store question sets on a collection,
run them, show metrics per question and compare two runs. It uses the same API keys as the REST API.
```

- [ ] **Step 2: Changelog**

In `CHANGELOG.md`, under `## [Unreleased]` → `### Added`, add after the "Live evaluation API" entry:

```markdown
- Web console evaluation screens: upload sets (with missing documents and line-numbered problems),
  start runs with retrieval and answer options, follow progress, cancel or run again, read metrics
  by cut-off, latency, answer metrics, the snapshot and per-question results (weakest first, failed
  questions, ranked documents, answers and citations), open a question in the Playground with the
  run's parameters, and compare two runs (metric changes stated with a sign and a word, snapshot and
  parameter changes, regressed, improved, unchanged and failed questions).
```

and under `### Changed`:

```markdown
- The evaluation set list fetches each set's latest run in one query, and results in set order are
  paged in SQL instead of being loaded in full for every page.
```

- [ ] **Step 3: Evaluation guide**

In `docs/guides/evaluation.md`, at the end of "## Evaluating a live collection", add:

```markdown
In the console, **Evaluation** lists the collection's sets and uploads new ones. A set's page starts
runs (Evaluate answers is disabled when no generation model is configured, and says when the model
is a paid remote API), shows progress with Cancel, marks a run whose collection revision differs
from the previous run, and compares two selected runs. A run's page shows the metrics by cut-off,
latency, answer metrics, the snapshot and every question, weakest first; a question opens in the
Playground with the run's parameters. A run on the server's default retrieval mode opens there as
hybrid, because the Playground always names a mode.
```

- [ ] **Step 4: Spec status**

In `docs/superpowers/specs/2026-12-01-live-evaluation-design.md`, replace the status line with:

```markdown
Date: 2026-12-01. Status: approved design; backend implemented (plan 1); console implemented
(plan 2, branch `evaluation-console`).
```

- [ ] **Step 5: Final verification**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
uv run pytest -q
npm --prefix web ci && npm --prefix web run lint && npm --prefix web run typecheck && npm --prefix web test
npm --prefix web run build && npm --prefix web run e2e
```

Expected: every command succeeds.

- [ ] **Step 6: Commit**

```bash
git add README.md CHANGELOG.md docs/guides/evaluation.md docs/superpowers/specs/2026-12-01-live-evaluation-design.md
git commit -m "Document the console's evaluation screens"
```

---

## After this plan

With plan 2 the live evaluation spec is complete, and with it the roadmap's "Evaluation endpoint and dashboard". Deliberately left out:

- **Deleting single runs from the console.** The API has `DELETE /eval-runs/{id}`, but the spec's screens do not list it; runs are kept until their set is deleted.
- **An evaluator-owned worker thread** so that stopping the server can interrupt a run. Today stopping waits for the run in progress (documented). Changing it touches shutdown behaviour and its documentation, so it deserves its own change.
- **Typed OpenAPI models for aggregates, results and comparisons.** This plan types the run `status`; the nested payloads stay `dict[str, Any]` in the schema, and the console's `types.ts` documents their shape.
- The other v0.2.0 roadmap items: the Python SDK, the sentence-transformers provider, more generation adapters, document management, OpenTelemetry.
