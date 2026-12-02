# Evaluation

## Running a benchmark

```bash
uv run rag-engine benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run rag-engine benchmark run path/to/config.toml --max-queries 100 --output benchmarks/reports
```

A benchmark config names a dataset, shared `base` settings and `variants`:

```toml
name = "my-comparison"
dataset = "../datasets/scifact"     # relative to the config file
split = "test"
k_values = [1, 3, 5, 10]
seed = 13                           # used when max_queries samples a subset
max_queries = 0                     # 0 = all queries

[base.embedding]
model = "BAAI/bge-small-en-v1.5"

[[variants]]
name = "bm25"
retrieval = { mode = "sparse" }

[[variants]]
name = "hybrid-rerank"
retrieval = { mode = "hybrid" }
reranking = { provider = "fastembed" }

[generation]                         # optional answer-level evaluation
variants = ["hybrid-rerank"]
[generation.pricing."model-id"]     # optional; enables cost estimates
input_per_million = 0.0
output_per_million = 0.0
```

Variants are deep-merged over `base`. Variants with identical embedding, chunking and lexical
settings share one index, so comparing retrieval modes or rerankers does not re-embed the corpus.
Environment variables and `rag-engine.toml` are ignored, so the config file fully determines a run
(except model downloads and the generation server).

## Datasets

Datasets use the BEIR layout (`corpus.jsonl`, `queries.jsonl`, `qrels/<split>.tsv`). Optional
query fields `answers` (list of reference strings) and `answerable` (boolean) enable answer-level
metrics and abstention evaluation. Queries with `answerable: false` need no relevance judgments.

Public datasets are not redistributed in this repository. Download them yourself and check their
licenses; see `benchmarks/datasets/README.md`.

## Metrics

All metrics are deterministic; no model is used as a judge.

Retrieval is evaluated at the **document** level: chunk hits are mapped to their source document
and only the first occurrence counts. The runner retrieves `3 × max(k)` chunks (capped by
`candidate_k`) so that enough distinct documents are available.

| Metric | Definition |
|---|---|
| Recall@k | relevant documents in the top k / all relevant documents |
| Precision@k | relevant documents in the top k / k |
| MRR@k | 1 / rank of the first relevant document within k, else 0 |
| nDCG@k | DCG with gain `2^grade − 1` and `log2(rank + 1)` discount, divided by the ideal DCG |
| Hit@k | 1 if any relevant document is in the top k |

Answer metrics (SQuAD-style normalization: lowercase, no punctuation or English articles):

| Metric | Definition |
|---|---|
| `exact_match` | normalized answer equals a reference |
| `token_f1` | best token-level F1 against the references |
| `contains_answer` | a normalized reference appears inside the normalized answer |
| `contains_answer_when_answered` | as above, over non-abstained answers only |
| `citation_validity` | valid citation markers / all markers written |
| `mean_citation_lexical_support`, `low_support_citation_rate` | see `Citation.lexical_support`; heuristic |
| `unsupported_rate` | answerable questions answered without any valid citation |
| `false_abstention_rate` | answerable questions the system declined |
| `correct_abstention_rate` | unanswerable questions the system declined |

An abstention on an answerable question scores 0 on `exact_match`, `token_f1` and
`contains_answer`, so declining never improves accuracy metrics. Generative answers rarely match
short references exactly; prefer `contains_answer` and inspect `per_query.jsonl`.

Operational measurements: per-stage latency (mean, p50, p95, max), end-to-end retrieval latency,
generation latency, indexing time and throughput, process memory before/after indexing (peak
working set on Windows only), context tokens and provider-reported token usage.

## Reports

Each run writes `benchmarks/reports/<UTC timestamp>_<name>/`:

- `manifest.json`: hardware, Python and package versions, embedding/reranker model IDs with the
  cached Hugging Face snapshot revision, generation provider and model, resolved settings per
  variant, dataset path, split and SHA-256 fingerprint, sample size and seed, start and end times,
  metric definitions. Local paths are rewritten to relative or `~`/`<tmp>` forms.
- `results.json`: aggregates per variant.
- `per_query.jsonl`: ranked documents, metrics, stage latencies, and answers when generated.
- `summary.md`: a table generated from `results.json`.

## Interpreting results

- Report sample sizes. Small sets (like the bundled smoke corpus) cannot separate methods.
- Latency depends on hardware, thread settings, other load and whether a model was loaded or
  downloaded during the run; compare variants from the same run.
- Model revisions for Ollama models are not recorded yet; record `ollama show <model>` output
  alongside reports when comparing generation runs.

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

Grades are integers from 1 to 10; a plain list gives every key grade 1. CSV uses the columns
`id,question,relevant,answers,answerable`. Columns are comma-separated and their names are
case-insensitive. In `relevant`, keys are separated by `;` and may carry a grade
(`errors.md:2;faq.md`), and `answers` separates references with `|`. A source key that ends in
`:<digits>` is always read as a key and a grade: `page:3` becomes the key `page` with grade 3.
Write `page:3:1` to keep the key `page:3`.

Sets are limited to `evaluation.max_set_items` questions (default 1,000) and are immutable;
upload a new set to change one. An oversized set is rejected as "the set has more than N
questions" without reading the rest of the file. Any other invalid file is rejected with its
problems and their line numbers, at most 100 of them, followed by "only the first 100 problems
are listed; fix them and upload again". Text with a lone surrogate escape is invalid. Documents
named in a set but missing from the collection are reported at upload and still count as
relevant, so a deleted document shows up as lower recall.

A run evaluates the set with one configuration: `mode`, `rerank`, `candidate_k`, `filters` and
`k_values` (default `[1, 5, 10]`), and with `"answers": true` also `top_k`, `budget_tokens`,
`temperature` and `max_tokens`. Retrieval metrics are the document-level metrics above, computed
from a separate retrieval of `3 × max(k)` chunks, capped by `candidate_k` and 200; answer
metrics are those of the benchmark runner. In an answer run, `candidate_k` applies to that
metrics retrieval only. The retrieval inside the answer uses the server's `candidate_k`, as
`POST /query` does.

Each run records a snapshot (collection revision, document and chunk counts, models, version),
its aggregates and every question's result. A failing question is recorded and the run continues;
Cancel keeps the results so far.

Only one run is queued or running at a time on a server, across all collections. Starting another
is refused with `evaluation_busy`, which tells the caller that some collection has a run in
progress. Cancel a run before you stop the server: stopping waits for the run in progress and
accepts no requests meanwhile, so the run can no longer be cancelled, and a second Ctrl+C does not
stop it. A run cut short by killing the process is marked `interrupted` the next time the server
starts, with the results stored so far. Run one server per data directory: a second server's
startup marks the first one's running run `interrupted`.

Comparing two runs of a set lists metric differences, snapshot and parameter changes, and the
questions that regressed, improved or stayed the same on one metric (nDCG at the largest shared
k, or `contains_answer` when both runs scored answers). Each metric says whether higher is better;
latency, `low_support_citation_rate`, `unsupported_rate` and `false_abstention_rate` are better
when lower. A question is classified on the difference rounded to 4 decimals and counts as
unchanged when that is below 0.001. Regressed and improved questions are ordered by the size of
the change, unchanged questions by their position in the set. Questions that a run stopped early
did not reach are reported as `skipped`, and `partial` says which runs have aggregates over only
part of the set. Runs with answers call the configured generation model once per question; with a
paid API that costs money.

In the console, **Evaluation** lists the collection's sets and uploads new ones. A set's page starts
runs (Evaluate answers is disabled when no generation model is configured, and says when the model
is a paid remote API), shows progress with Cancel, marks a run whose collection revision differs
from the previous run, and compares two selected runs. A run's page shows the metrics by cut-off,
latency, answer metrics, the snapshot and every question, weakest first; a question opens in the
Playground with the run's parameters. A run on the server's default retrieval mode opens there as
hybrid, because the Playground always names a mode.
