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
