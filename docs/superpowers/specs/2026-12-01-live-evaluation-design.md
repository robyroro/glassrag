# Live evaluation design (v0.2.0)

Date: 2026-12-01. Status: approved design; backend implemented (plan 1, branch
`evaluation-backend`); console not implemented (plan 2).

## Purpose

`rag-engine benchmark run` answers "which method is better on a public dataset": it builds
throwaway indexes from a BEIR corpus and writes a report to disk. It cannot answer the question an
operator has about their own deployment: "does my collection still find the right documents for
my questions, and did the last re-ingestion or settings change make it better or worse?"

Live evaluation answers that. An operator stores a set of questions with the documents that
should come back (and optionally reference answers) on a collection, runs it against the live
collection with chosen query parameters, keeps every run, and compares any two runs of the same
set question by question.

Success means an operator can, from the API or the console: upload a set, see which judged
documents are missing from the collection, run it with or without answer generation, watch its
progress or cancel it, read aggregate and per-question metrics, and compare two runs to see which
questions regressed and whether the collection, the models or only the parameters changed.

## Scope

In this design:

1. Evaluation sets stored per collection, uploaded as JSONL or CSV, immutable.
2. Runs as persisted background jobs against the live collection: retrieval metrics always,
   answer metrics when requested and a generation model is configured.
3. Per-question results, aggregates, an environment snapshot per run, and run comparison.
4. Console screens for sets, runs, results and comparison, and a link from a result to the
   Playground.

Out of scope: a `rag-engine eval` CLI command (it can be added on the same service, or come with
the Python SDK), viewing the CLI benchmark reports in `benchmarks/reports/`, model-judged answer
quality (metrics stay deterministic, as in the benchmark runner), several variants inside one run,
concurrent runs, and charts.

Delivery is two plans and two pull requests: plan 1 is the backend (storage, service, API,
documentation), plan 2 is the console (screens, Playground link, end-to-end test).

## Concepts

### Evaluation set

A set belongs to one collection and has an `id`, a `name` unique within the collection, an
optional `description`, `created_at` and its `items`. Sets are immutable: changing a set means
uploading a new one. Two runs of one set therefore always ask the same questions, which is what
makes comparison meaningful. Deleting a set deletes its runs; deleting a collection deletes its
sets and runs.

An item has:

| Field | Type | Rules |
|---|---|---|
| `id` | string | optional; defaults to `q1`, `q2`, … in file order; unique within the set; at most 128 characters |
| `question` | string | required, not blank, at most 4,000 characters |
| `relevant` | list of source keys, or object `{source_key: grade}` | a list gives each key grade 1; grades are integers from 1 to 10; required (non-empty) when `answerable` is true, must be empty when it is false |
| `answers` | list of strings | optional reference answers, used only by answer runs |
| `answerable` | boolean | default `true`; `false` items test correct abstention |

Relevance is judged at the **document** level by `source_key`. Document IDs derive from the
collection and the source key (`core/ids.py`), so a judgment stays valid across re-ingestion and
new versions, unlike chunk IDs. The benchmark runner also scores at the document level.

### Upload formats

- **JSONL:** one item per line with the fields above. Blank lines are ignored.
- **CSV:** UTF-8 with a header row; columns `id,question,relevant,answers,answerable` (only
  `question` is required). Columns are comma-separated and header names are case-insensitive.
  `relevant` separates keys with `;` and takes an optional `:grade` (`errors.md:2;timeouts.md`).
  A source key that ends in `:<digits>` is always read as key and grade: `page:3` becomes the key
  `page` with grade 3, and `page:3:1` keeps the key `page:3`. `answers` separates references
  with `|`. `answerable` accepts `true`/`false` (case-insensitive) and defaults to true when
  empty.

The format is chosen by the file extension (`.jsonl`, `.csv`), falling back to the content type.

Validation collects problems and rejects the upload with **422 `eval_set_rejected`** whose
`details` is a list of `{"line": n, "message": "..."}` (line numbers count from 1 and include the
CSV header; `line` is null for file-level problems). At most 100 problems are listed, followed by
a closing problem, "only the first 100 problems are listed; fix them and upload again". Rules: at
least one item, at most `evaluation.max_set_items` (default 1,000; a larger set is reported as
"the set has more than N questions" without reading further), the field rules above, unique IDs,
text that can be encoded as UTF-8 (a lone surrogate escape is rejected), and the upload size
limit `api.max_upload_bytes`. A name already used in the collection is **409 `conflict`**.

Source keys that do not exist in the collection are accepted. The upload response lists them as
`missing_documents` (each with the item IDs that cite it). At run time they still count as
relevant, so they lower recall: deleting a document a question depends on must show up as a
regression, not silently drop the question.

### Run

A run evaluates one set with one configuration. Its parameters:

| Parameter | Default | Meaning |
|---|---|---|
| `mode`, `rerank`, `candidate_k`, `filters` | server settings | as in `POST /retrieval` |
| `k_values` | `[1, 5, 10]` | cut-offs for retrieval metrics; 1 to 6 distinct integers from 1 to 100 |
| `answers` | `false` | also generate and score answers |
| `top_k`, `budget_tokens`, `temperature`, `max_tokens` | server settings | as in `POST /query`; only with `answers` |

Retrieval asks for `3 × max(k_values)` chunks (capped by `candidate_k`), maps hits to their
documents and keeps each document's first occurrence, as the benchmark runner does. Answer runs
then call the same code path as `POST /query` without streaming, which retrieves again at
`top_k`. Retrieval metrics and retrieval latency always come from the first call, so they mean
the same thing in retrieval and answer runs and the two kinds of run stay comparable. A run's
`candidate_k` applies to that first retrieval only; the retrieval inside the answer uses the
server's `candidate_k`, as `POST /query` does.

Status values: `queued`, `running`, `completed`, `failed`, `cancelled`, `interrupted`. A run
records `total`, `processed`, `errors`, `created_at`, `started_at`, `finished_at`, its parameters,
an environment **snapshot** taken when it starts, and, once it ends, its **aggregates**.

The snapshot holds: the collection revision, document and chunk counts, embedding provider and
model, reranker model (or none), generation provider and model (answer runs), and the rag-engine
version. Comparison uses it to say why numbers moved.

Aggregates hold, for each metric and each k, the mean over questions that did not error; the
retrieval latency mean, p50 and p95; and for answer runs the answer metrics the benchmark runner
reports (`exact_match`, `token_f1`, `contains_answer`, `contains_answer_when_answered`,
`citation_validity`, `mean_citation_lexical_support`, `low_support_citation_rate`,
`unsupported_rate`, `false_abstention_rate`, `correct_abstention_rate`), generation latency and
token usage. Aggregates of a cancelled or interrupted run cover the processed questions and carry
`partial: true`. Unanswerable items take part in abstention metrics only.

A per-question **result** holds: the item ID, the ranked documents (source key, document ID,
title, best chunk score and score kind) up to `max(k_values)`, the metrics per k, the rank of the
first relevant document (or null), retrieval latency and per-stage latencies, the relevant source
keys missing from the collection, and for answer runs the answer status, text, citations (marker,
source key, chunk ID, lexical support), answer metrics, generation latency and token usage. A
question that fails records `error: {code, message}` instead of metrics.

## Architecture

### Components

| Unit | Responsibility |
|---|---|
| `evaluation/sets.py` (new) | item model, JSONL and CSV parsing, validation with line numbers |
| `evaluation/answers.py` (new) | answer scoring moved out of `runner.py`: per-answer metrics and their summary, shared by the benchmark runner and live evaluation |
| `evaluation/aggregate.py` (new) | aggregates computed from stored per-question results, shared by finished, cancelled and interrupted runs |
| `evaluation/live.py` (new) | `LiveEvaluator`: runs one set against a `RAGEngine`, writes progress and results, honours cancellation, builds the snapshot and aggregates |
| `evaluation/compare.py` (new) | compares two runs: metric deltas, snapshot differences, per-question classification |
| `storage/sqlite.py` | migration v3 and the set, run and result methods |
| `api/evaluation.py` (new), `api/schemas.py` | the endpoints (routes) and their response models; `api/app.py` wires them |
| `config.py` | `EvaluationSettings`: `max_set_items` |

`metrics.py` is reused unchanged. Moving answer scoring to `evaluation/answers.py` leaves
benchmark aggregates unchanged; per-query answer records gain `answerable`, token counts and
generation latency so a summary can be recomputed from stored records.

### Storage (migration v3)

```sql
CREATE TABLE eval_sets (
    id TEXT PRIMARY KEY,
    collection TEXT NOT NULL REFERENCES collections(name) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    items TEXT NOT NULL,            -- JSON list of items
    item_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (collection, name)
);
CREATE TABLE eval_runs (
    id TEXT PRIMARY KEY,
    set_id TEXT NOT NULL REFERENCES eval_sets(id) ON DELETE CASCADE,
    collection TEXT NOT NULL,
    status TEXT NOT NULL,
    params TEXT NOT NULL,           -- JSON
    snapshot TEXT,                  -- JSON, set when the run starts
    total INTEGER NOT NULL,
    processed INTEGER NOT NULL,
    errors INTEGER NOT NULL,
    aggregates TEXT,                -- JSON, set when the run ends
    error TEXT,                     -- JSON {code, message} when the run failed
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX eval_runs_set ON eval_runs (set_id, created_at);
CREATE INDEX eval_runs_status ON eval_runs (status);
CREATE TABLE eval_results (
    run_id TEXT NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,      -- the item's index in the set
    item_id TEXT NOT NULL,
    result TEXT NOT NULL,           -- JSON
    PRIMARY KEY (run_id, position)
) WITHOUT ROWID;
```

The store already enables `PRAGMA foreign_keys`. IDs are random hex like ingestion job IDs. A run
of 1,000 questions with answers takes a few megabytes; runs are kept until deleted.

### Execution

- `POST …/runs` validates the parameters, checks that the set exists, refuses with
  **409 `evaluation_busy`** if any run is `queued` or `running` on this server (across all
  collections, so a caller can tell that some collection has a run in progress), and with
  **503 `configuration_error`** if `answers` is requested and no generation provider is
  configured. It stores the run as `queued` and starts it as a background task (FastAPI runs
  synchronous tasks in its thread pool, as it does for ingestion jobs). The busy check and the
  insert happen under the store's lock so two requests cannot both start a run.
- The evaluator takes the snapshot, sets `running`, then processes items in order. After each item
  it writes the result row and updates `processed` and `errors`. Between items it checks a
  cancellation flag (an in-process set of run IDs that `POST …/cancel` fills); a cancelled run
  ends `cancelled` with partial aggregates.
- A failing item (provider timeout, generation error) records its error and the run continues. If
  every item fails the run ends `failed` with the last error. An unexpected exception in the
  evaluator itself ends the run `failed` and is logged.
- Cancel a run before stopping the server: stopping waits for the run in progress and accepts no
  requests meanwhile, and a second Ctrl+C does not stop it. On startup the app marks runs left
  `queued` or `running`, for example by killing the process, as `interrupted`, computing partial
  aggregates from the stored results. Run one server per data directory, since a second server's
  startup would mark the first one's running run `interrupted`.
- A run of a deleted set or collection stops at its next item: the evaluator treats a missing run
  row as cancellation.

### API

All paths are under `/api/v1/collections/{name}` and require access to that collection, like the
rest of the API (collection-scoped keys apply).

| Method and path | Result |
|---|---|
| `POST /eval-sets` | multipart `name`, `description`, `file`; **201** with the set summary and `missing_documents` |
| `GET /eval-sets` | page of set summaries (`limit`, `offset`), newest first, each with its latest run summary |
| `GET /eval-sets/{set_id}` | the set with its items |
| `DELETE /eval-sets/{set_id}` | **204**; **409 `conflict`** while one of its runs is queued or running |
| `POST /eval-sets/{set_id}/runs` | JSON parameters; **202** with the run |
| `GET /eval-sets/{set_id}/runs` | page of runs, newest first, without per-question results |
| `GET /eval-runs/{run_id}` | the run with progress and aggregates |
| `GET /eval-runs/{run_id}/results` | page of results (`limit` ≤ 200, `offset`); `sort` = `position` (default) or a metric name such as `ndcg@10`, ascending so the weakest come first, errors last; `filter` = `errors` returns only failed items |
| `POST /eval-runs/{run_id}/cancel` | **202** with the run; **409 `conflict`** if it has already ended |
| `DELETE /eval-runs/{run_id}` | **204**; **409 `conflict`** while it is queued or running |
| `GET /eval-runs/compare?base=&candidate=` | the comparison; **400 `invalid_input`** if the runs belong to different sets or either has not ended |

Unknown set or run IDs, or IDs from another collection, are **404 `not_found`**. The new error
classes are `EvalSetRejectedError` (`eval_set_rejected`, 422, a subclass of `InvalidInputError`
placed before it in the status mapping) and `EvaluationBusyError` (`evaluation_busy`, 409, a
subclass of `ConflictError`). `docs/api/rest.md` documents every endpoint with examples.

### Comparison

The comparison returns:

- for each aggregate metric present in both runs: base value, candidate value, difference and
  `higher_is_better` (false for retrieval latency and for `low_support_citation_rate`,
  `unsupported_rate` and `false_abstention_rate`);
- snapshot differences as a list of `{field, base, candidate}` (for example the collection
  revision or the embedding model) and parameter differences in the same form;
- each question classified as `regressed`, `improved` or `unchanged` on a primary metric, with
  both values. The primary metric defaults to nDCG at the largest `k` both runs computed, or to
  `contains_answer` when both runs scored answers, and can be set with `metric=`. Questions are
  classified on the difference rounded to 4 decimals, and a difference below 0.001 counts as
  unchanged. `regressed` and `improved` are ordered by the size of the change, `unchanged` by
  position in the set. A question that errored in either run is listed separately under
  `errors`;
- `unscored`, the number of questions without the metric in one of the runs, and `skipped`, the
  number not compared because a run stopped early (cancelled or interrupted);
- `partial`, whether each run's aggregates cover only part of the set.

## Console

A new **Evaluation** item in the main navigation, between Playground and Ingestion, scoped to the
collection in `?collection=` like the other screens. It follows the console's visual system,
voice, notices and accessibility rules (`2026-12-01-web-console-design.md`).

1. **Sets** (`/evaluation`): a table of the collection's sets with question count and the latest
   run (status, nDCG@10, date). **Upload set** asks for a name, a description and a file, then
   shows `missing_documents` warnings or the line-numbered errors. **Delete** asks for
   confirmation. The empty state shows a short JSONL and CSV example.
2. **Set** (`/evaluation/sets/:setId`): the **Run evaluation** form (mode, rerank, candidate count,
   filters, k values, **Evaluate answers** with generation options; the checkbox is disabled with
   a reason when `GET /models` reports no generation model). Below it, the runs table: date,
   status with progress and **Cancel** while running (polled like ingestion jobs), a parameter
   summary and headline metrics, and a marker when the collection revision differs from the
   previous run. Selecting two finished runs enables **Compare**. The set's questions sit in a
   collapsible section.
3. **Run** (`/evaluation/runs/:runId`): a metric × k table, latency, answer metrics, the snapshot
   and parameters, then the per-question table, weakest first. Expanding a question shows the
   ranked documents with relevant ones marked, missing documents, and for answer runs the answer
   with its citations. **Open in Playground** opens the Playground with the same question and
   parameters.
4. **Compare** (`/evaluation/compare?base=&candidate=`): metric table with base, candidate and the
   difference (the direction is stated with a sign and text, not colour alone), snapshot and
   parameter differences, then regressed, improved, unchanged and errored questions with the
   primary metric before and after.

The Playground learns to read `question`, `kind`, `mode`, `top_k`, `rerank`, `candidate_k`,
`budget_tokens`, `temperature` and `filters` from its URL as the query bar's initial values,
without running the query.

## Error handling

- Upload problems come back together, with line numbers, so a file is fixed in one pass.
- Starting a run reports a busy server, a missing generation model or invalid parameters before
  anything runs; the console shows these next to the form.
- Item failures are recorded per question and counted; the console shows the count and a filter
  for them, and the run page states when aggregates exclude failed questions or are partial.
- A run that ends `interrupted` or `failed` keeps its results; the console explains the status
  and offers to run the set again with the same parameters.

## Testing

1. **Python:** JSONL and CSV parsing and every validation rule with line numbers; the evaluator
   with a test engine (retrieval metrics against hand-computed values, answer metrics, a failing
   item, all items failing, cancellation, a deleted set mid-run, the snapshot); benchmark output
   unchanged after the answer-scoring move; migration v3 and cascading deletes; comparison
   classification and ordering; the API (201, 202, 204, 400, 404, 409 `conflict` and
   `evaluation_busy`, 422 with details, 503, collection-scoped keys); startup marks unfinished
   runs `interrupted`.
2. **Web:** unit tests for parsing helpers and the Playground URL parameters, page tests for the
   four screens with a mocked API, each checked with axe-core.
3. **End-to-end:** upload a set, run it twice with different modes on the end-to-end server,
   open a run's results, and compare the two runs.

## Risks

- **Runs compete with live traffic.** One run at a time limits the impact; answer runs with a
  remote provider also spend money, which the console states next to the checkbox.
- **Long answer runs and restarts.** Results are written per question, so a restart loses at most
  the item in progress, and the run is marked `interrupted` rather than left `running`.
- **Judgments by source key drift if files are renamed.** Renamed files show up as missing
  documents at upload and as lower recall in runs, which is the intended signal.
