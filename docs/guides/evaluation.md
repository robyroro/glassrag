# Evaluation

## Running a benchmark

```bash
uv run glassrag benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run glassrag benchmark run path/to/config.toml --max-queries 100 --output benchmarks/reports
```

A benchmark config names a dataset, shared `base` settings and `variants`:

```toml
name = "my-comparison"
dataset = "../datasets/scifact"     # relative to the config file
split = "test"
k_values = [1, 3, 5, 10]
seed = 13                           # used when max_queries samples a subset
max_queries = 0                     # 0 = all queries
# unanswerable_queries = 79         # how many of the sample are unanswerable (default: their share)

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
Environment variables and `glassrag.toml` are ignored, so the config file fully determines a run
(except model downloads and the generation server).

Two more keys:

- `extends = "_base.toml"` loads another config first and merges this one over it (relative paths
  are resolved against the file that names them; lists such as `variants` replace the parent's).
  The suite's per-dataset configs use it to share one set of variants.
- `ignore_identical_ids = true` drops a retrieved document whose ID equals the query ID before
  scoring, as the BEIR toolkit does. ArguAna needs it: most of its queries are also corpus
  documents, and finding the argument itself is not a hit.

## Benchmark suite

`benchmarks/suites/retrieval-v1.toml` runs six public datasets as one unit:

| Benchmark | Task | Language | Documents | Queries (split) |
|---|---|---|---:|---:|
| `scifact` | scientific claim → evidence abstracts | English | 5,183 | 300 (test) |
| `nfcorpus` | health question → medical papers (graded) | English | 3,633 | 323 (test) |
| `arguana` | argument → counter-argument | English | 8,674 | 1,406 (test) |
| `scidocs` | paper title → cited papers | English | 25,657 | 1,000 (test) |
| `miracl-sw` | native-speaker question → Wikipedia passages | Swahili | 131,924 | 482 (dev) |
| `miracl-yo` | native-speaker question → Wikipedia passages | Yoruba | 49,043 | 119 (dev) |

```bash
uv run glassrag benchmark datasets list               # catalog, install and verification state
uv run glassrag benchmark datasets fetch              # the whole catalog, or name some
uv run glassrag benchmark suite run benchmarks/suites/retrieval-v1.toml
uv run glassrag benchmark suite run benchmarks/suites/retrieval-v1.toml --max-queries 20
```

`--max-queries` samples queries (seeded); the corpora are still indexed in full, so even a quick
run indexes about 220k documents. A full run takes a few hours on a laptop CPU.

The English datasets use `BAAI/bge-small-en-v1.5` and the variants `bm25`, `dense`, `hybrid` and
`hybrid-rerank` (`Xenova/ms-marco-MiniLM-L-6-v2`, depth 30). The MIRACL datasets use
`minishlab/potion-multilingual-128M`, a static multilingual embedding that is weak but fast enough
to embed 132k passages on a CPU, and no reranker (the bundled one is English-only). Variant names
are shared so that the suite can average them; the summary lists the model behind each.
`benchmarks/suites/multilingual-v2.toml` adds `intfloat/multilingual-e5-small` on the two MIRACL
datasets (about 2.5 hours of indexing on a 12-thread CPU).

### Datasets and verification

The dataset catalog (`glassrag.evaluation.catalog`) pins every download: HTTPS URL (Hugging
Face URLs at a fixed commit), byte size and SHA-256, plus the fingerprint of the converted dataset,
the SHA-256 over `corpus.jsonl`, `queries.jsonl` and `qrels/<split>.tsv` that every report records.
`fetch` downloads into `benchmarks/datasets/.downloads/`, refuses a file whose size or hash
differs, converts it (BEIR archives are copied member by member, MIRACL is rewritten into the BEIR
layout deterministically) and checks the fingerprint, then writes `dataset.json` with the
provenance. A directory unpacked by hand is adopted if it matches and refused otherwise
(`--force` moves it aside; nothing is deleted). `verify` recomputes the fingerprints.

`suite run` checks every dataset before indexing anything: a missing dataset names the fetch
command, and a dataset that differs from the catalog stops the run unless `--allow-modified` is
given. Each report's manifest records whether its dataset matched the catalog, and the git commit
and dirty state of the checkout.

### Suite reports

A suite writes `benchmarks/reports/<UTC timestamp>_<suite>/` with one ordinary report directory
per benchmark plus:

- `suite.json`: the suite, git state, times, the primary metric per benchmark and variant, the
  macro average, every comparison with the baseline, datasets, fingerprints and models;
- `summary.md`: the same as tables.

The comparisons pair each variant with the baseline (`bm25`) query by query on the primary metric
(nDCG@10): the mean difference, a 95% paired bootstrap interval (10,000 resamples) and a
two-sided paired randomization p-value (10,000 sign flips), Holm-adjusted over all comparisons of
the suite. All resampling is seeded, so a rerun gives the same intervals and p-values.

## Passage evidence on long documents

Document-level metrics cannot separate chunking strategies on long documents: every strategy finds
the right paper, and what differs is whether the chunks a model reads contain the answer. Datasets
whose queries carry `evidence` (per annotator, a list of passage texts) get passage-level metrics
when the config sets `evidence_budgets`:

```toml
evidence_budgets = [256, 512, 1024, 2048]   # tokens
scopes = ["document", "corpus"]              # default ["corpus"]
```

- The runner parses each judged document with the engine's own parser and locates every evidence
  passage in the extracted text, so its offsets match the chunks' character offsets. Passages not
  found verbatim are reported and not scored.
- For a budget of B tokens, retrieved chunks are taken in rank order until B is reached; the chunk
  that crosses B is cut proportionally. Every chunking reads at most B tokens, so large and small
  chunks are compared on equal context (overlap spends budget on repeated text).
- `evidence_recall@B`: per annotator, the mean fraction of each evidence passage's characters inside
  the selected text; the best annotator counts. `evidence_hit@B`: 1 when at least one passage is at
  least half covered.
- Scope `document` restricts retrieval to the query's judged documents with a metadata filter (the
  runner stores each corpus ID as metadata `bench_doc`): the "ask this document" case. Scope
  `corpus` searches the whole collection. Each variant runs once per scope without re-indexing,
  and result names get a `@scope` suffix when more than one scope runs.

`evidence_returned = true` scores the hits a variant actually returns instead of filling a fixed
budget, so that a depth policy (a different `top_k`, or adaptive depth) is judged on both what it
finds and what it costs: `returned_chunks`, `returned_tokens`, `returned_evidence_recall` and
`returned_evidence_hit` per query. It cannot be combined with `evidence_budgets`, because a budget
would hide the depth policy. `benchmarks/configurations/depth/qasper-depth.toml` compares fixed
and adaptive depths this way.

`context_budgets = [B, ...]` scores the context the assembler builds from a variant's hits, as
`query` would pass it to the model: for each budget, `context_evidence_recall@B` and
`context_evidence_hit@B` (defined as above, on the assembled context), and what it costs,
`context_tokens@B` and `context_chunks@B`. Each context item records the character ranges of its
chunk it contains (`spans`: the whole chunk, a truncated prefix, or the kept sentences), which is
how compressed contexts are scored. Variants differ in `context` settings (cap, compression) over
the same index; it cannot be combined with `evidence_budgets`.
`benchmarks/configurations/context/qasper-context.toml` compares the cap and extractive
compression this way.

Answer quality: with `[generation] variants`, each answer is scored against the references
(token F1, exact match, containment; an abstention on an answerable question scores 0), and the
summary adds the false abstention rate (answerable questions), the correct abstention rate
(questions marked `answerable: false`), citation validity and, with `grounding.entailment =
"onnx"`, the entailed citation rate. When a dataset has unanswerable questions, `max_queries`
samples them separately: `unanswerable_queries` of them and the rest answerable. A query without
judged documents can name its document in `metadata.document`, which the document scope then
restricts it to. Reports keep these scores per question, so `glassrag benchmark compare
--metric token_f1` (or `false_abstention`, `correct_abstention`, `exact_match`,
`contains_answer`) compares two models with a paired test.
`benchmarks/configurations/answers/qasper-answers.toml` compares two local models on `qasper-qa`
this way, and `qasper-abstention.toml` measures the answerability check on the same questions.
`qasper-qa-dev` (fetch it with `glassrag benchmark datasets fetch qasper-qa-dev`) is the Qasper
dev split in the same form (281 papers, 952 questions, 60 unanswerable): tune prompts and
thresholds on it and keep the test split for the final comparison. With the check on, each
answer record also has `answerability_answerable` and `answerability_latency_ms`.

Multi-step retrieval is measured on multi-hop questions: `hotpotqa` (fetch it with `glassrag
benchmark datasets fetch hotpotqa`) is the HotpotQA distractor dev set with the context
paragraphs of all 7,405 questions pooled into one corpus of 66,635 paragraphs, so each question
searches every paragraph, including other questions' distractors. Each question has two
supporting paragraphs (its relevance judgments), a short reference answer and its type
(`bridge` or `comparison`) in `metadata.type`. `complete@k` tells whether both supporting
paragraphs were retrieved. `benchmarks/configurations/multihop/hotpotqa-multistep.toml` answers
500 questions with two local models, each with single-step and multi-step retrieval, and
`scripts/multihop_analysis.py REPORT --pair single-3b:multi-3b` breaks the result down by
question type, rounds and stop reasons. The mirror the catalog downloads from is pinned to a
commit and verified by SHA-256, because the original host serves the file over plain HTTP only.

`musique` (fetch it with `glassrag benchmark datasets fetch musique`) is MuSiQue-Ans dev, built
the same way: the paragraphs of all 2,417 questions pooled into one corpus of 21,100 paragraphs.
Its questions need two, three or four supporting paragraphs (`metadata.type` is `2-hop`, `3-hop`
or `4-hop`; `metadata.shape` the finer question shape), and the reference answers include the
dataset's answer aliases. `benchmarks/configurations/multihop/musique-multistep.toml` compares
single-step and multi-step retrieval on 500 of them. The authors distribute MuSiQue from Google
Drive, so the catalog downloads it from a Hugging Face mirror pinned to a commit and verified by
SHA-256 (a second, independent mirror holds the same file).

`2wikimultihopqa` (fetch it with `glassrag benchmark datasets fetch 2wikimultihopqa`) is the
2WikiMultihopQA dev set, built the same way: the context paragraphs of all 12,576 questions pooled
into one corpus of 54,957 paragraphs. `metadata.type` is `compositional`, `inference`, `comparison`
(two supporting paragraphs each) or `bridge_comparison` (four). The authors distribute all splits in
one Dropbox archive, so the catalog downloads `dev.json` from a Hugging Face mirror pinned to a
commit and verified by SHA-256; its size and CRC-32 equal those in the authors' archive.
`benchmarks/configurations/graph/2wikimultihopqa.toml` compares retrieval with and without graph
expansion on 1,000 of them. `scripts/multihop_analysis.py REPORT --metric complete@5 --pair
single:default` prints the change per question type with its interval and p-value. It reads the
question types from the dataset, at the path the manifest recorded; for a report made on another
machine, the published ones included, add `--dataset benchmarks/datasets/2wikimultihopqa`.

Graph expansion is also measured on the other two:
`benchmarks/configurations/multihop/musique-graph.toml` compares single-step retrieval, graph
expansion and graph expansion on top of multi-step retrieval
(answers from qwen2.5:7b for the first two), and `hotpotqa-graph.toml` compares single-step
retrieval with graph expansion, retrieval only. Per-query rows of a graph variant carry a `graph`
object (neighbour and entity counts, the placed documents, the build time when the query built
the graph). `benchmarks/configurations/graph/scifact-graph-check.toml` and
`nfcorpus-graph-check.toml` measure what it costs on single-hop questions, and
`graph/*-placement.toml` compare the placements on all four sets.

Query routing (`retrieval.mode = "auto"`) needs no new run: it picks one of the modes a suite
already ran on the same index, so its per-query score is that mode's score.
`scripts/routing_analysis.py SUITE_REPORT` routes every query of a suite report with `bm25`,
`dense` and `hybrid` variants and compares the result with hybrid (paired bootstrap interval,
Holm-adjusted randomization test) and with the per-query oracle.

Corpus documents may set `"format": "md"` so that the Markdown parser keeps headings, which the
structure strategy and contextual headers use. `benchmarks/suites/chunking-v1.toml` runs nine
chunkings on Qasper with BM25, dense and hybrid retrieval in both scopes, compared with the
default (recursive 256 tokens, hybrid, document scope) on `evidence_recall@1024`.

## Comparing reports

```bash
uv run glassrag benchmark compare BASE_REPORT NEW_REPORT                # common variants
uv run glassrag benchmark compare REPORT REPORT --base-variant bm25 --new-variant hybrid
uv run glassrag benchmark compare BASE NEW --metric recall@10 --json
```

For every variant both reports have (or for the named pair), the table gives both means, the
difference with its interval and p-value, and whether the per-query scores are identical. It warns
when the dataset fingerprints differ or when the two sides judged different queries. Use it to
check that a rerun reproduces a committed report and to measure an experiment against the suite's
baseline. p-values from `compare` are not adjusted; when testing several variants, adjust them or
use a suite.

## Datasets

Datasets use the BEIR layout (`corpus.jsonl`, `queries.jsonl`, `qrels/<split>.tsv`). Optional
query fields `answers` (list of reference strings) and `answerable` (boolean) enable answer-level
metrics and abstention evaluation. Queries with `answerable: false` need no relevance judgments.

Public datasets are not redistributed in this repository. The suite's datasets are fetched and
verified with `glassrag benchmark datasets fetch`; others can be placed by hand. Check each
dataset's license; see `benchmarks/datasets/README.md`.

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
| complete@k | 1 if every relevant document is in the top k (multi-hop: all supporting passages); benchmark runner only |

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

- `manifest.json`: hardware, Python and package versions, the git commit and whether the checkout
  had uncommitted changes, embedding/reranker model IDs with the cached Hugging Face snapshot
  revision, generation provider and model, resolved settings per variant, dataset path, split,
  SHA-256 fingerprint and catalog match, `ignore_identical_ids`, sample size and seed, start and
  end times, metric definitions. Local paths are rewritten to relative or `~`/`<tmp>` forms.
- `results.json`: aggregates per variant.
- `per_query.jsonl`: ranked documents, metrics, stage latencies, and answers when generated.
- `summary.md`: a table generated from `results.json`.

## Interpreting results

- Report sample sizes. Small sets (like the bundled smoke corpus) cannot separate methods.
- Read differences together with their intervals. A difference whose interval includes zero, or
  whose Holm-adjusted p-value is above 0.05, is not evidence that one variant is better. MIRACL
  Yoruba has only 119 queries, so its intervals are wide.
- Retrieval metrics of a rerun on the same machine, data and model files are identical (checked
  with `benchmark compare` on 2026-12-03); latency is not.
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
progress. Stopping the server ends a run in progress after its current question and marks it
`interrupted`, keeping the results so far; shutdown waits at most 10 seconds for that question. A
run cut short by killing the process is marked `interrupted` the next time the server starts,
with the results stored so far. Run one server per data directory: a second server's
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
