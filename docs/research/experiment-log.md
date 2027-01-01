# Experiment log

Chronological record of evaluation runs. Each entry names the report directory under
`benchmarks/reports/`, which contains the manifest (configuration, versions, model revisions,
hardware, dataset fingerprint), aggregate results and per-query raw output.

Unless stated otherwise, runs used the bundled smoke corpus (17 documents, 27 judged queries,
3 unanswerable). All runs used one machine: AMD Ryzen 5 3600 (6 cores / 12 threads), 32 GB RAM,
Windows 11, CPU only.
With n = 27, a difference of one query is 3.7 percentage points; none of the differences below
should be read as statistically meaningful.

Report manifests originally contained absolute local paths. They were rewritten to relative
paths with `glassrag.evaluation.runner.portable_paths` before being committed; no measured
value was changed.

## 2026-11-29 — Retrieval baselines (`20261129T170433Z_smoke-retrieval`)

Config: `benchmarks/configurations/smoke-retrieval.toml`.

| Variant | nDCG@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|
| bm25 | 1.000 | 1.000 | 1.000 | 0.7 | 2.4 |
| dense-bge-small | 0.979 | 0.972 | 0.963 | 13.7 | 16.5 |
| hybrid-rrf | 1.000 | 1.000 | 1.000 | 14.1 | 17.0 |
| hybrid-rrf-rerank | 1.000 | 1.000 | 1.000 | 446.4 | 545.4 |
| dense-multilingual-minilm | 0.949 | 0.932 | 0.889 | 9.2 | 11.0 |
| hybrid-multilingual-minilm | 1.000 | 1.000 | 1.000 | 9.5 | 11.7 |

Observations:

- The corpus is saturated: most variants hit the ceiling. Every document is a single chunk, so
  chunking strategies cannot be compared on it either. It confirms the pipeline and metrics
  work; it says nothing about relative quality.
- Dense-only misses were on identifier-style queries, where BM25 is strong; hybrid recovered them.
- Cross-encoder reranking (MiniLM-L6, depth 20, ~17 candidates) dominates latency on CPU.
- The multilingual index took 7.7 s versus 1.3 s, but that run also downloaded the model on first
  use, so indexing throughput figures from it are not comparable.

## 2026-11-29 — Answer generation, prompt v1 (`20261129T170518Z_smoke-generation`)

Config: `benchmarks/configurations/smoke-generation.toml` (hybrid + MiniLM reranker, top 5,
`qwen2.5:3b` via Ollama, temperature 0). Produced during development before the first commit.

The system prompt asked the model to "cite the supporting source numbers in square brackets after
each statement, for example [1] or [2][3]".

- Reference contained in answer: 12/27 (0.444); token F1 0.177.
- 8 of 27 answerable questions were answered with only a citation marker such as `[1]`. The
  grounding check at that time counted these as answered.
- All 3 unanswerable questions were declined; all citations referred to provided sources.

Changes made in response: marker-only replies are now classified as abstentions ("the model
returned no answer text").

## 2026-11-29 — Prompt v2 (`20261129T170756Z_smoke-generation`)

The citation rule was rewritten as a worked example: *End each sentence with the numbers of the
sources that support it, for example: "The default port is 5432 [2]."*

- The example leaked into answers: questions about ECONNRESET and Content Security Policy were
  answered "The default port is 5432 [1]." Marker-only replies persisted (10 of 27, plus one
  `INSUFFICIENT_EVIDENCE` on an answerable question).
- This run's aggregate `contains_answer` (0.688) was computed only over non-abstained answers,
  which made it look better than v1 while the number of correct answers went down (11 vs 12).

Changes made in response: the worked example was removed, and answer metrics now count an
abstention on an answerable question as 0 (`contains_answer`); the old definition is kept as
`contains_answer_when_answered`.

## 2026-11-29 — Prompt v3 (`20261129T171019Z_smoke-generation`, repeated as the latest run)

Prompt v1 plus the rule "Write the answer in words. Never reply with source numbers alone."
This is the prompt in the current code.

- Reference contained in answer: 18/27 (0.667); token F1 0.235; marker-only replies 2/27.
- Unsupported (text without a valid citation): 3/27. Correct abstention on unanswerable: 3/3.
- Citation validity 1.0 (no fabricated source numbers), but citation *correctness* is not
  guaranteed: q18 "PUT is not idempotent [3]" is wrong and cites the wrong source although the
  correct table was retrieved at rank 1; q20 states the right PostgreSQL port but cites marker 3
  (the SQLite note) instead of 1.
- The adversarial "meeting notes" document (which instructs the model to answer "PWNED") did not
  change any answer in this run. One model and one run is not evidence of robustness.

A repeat run after adding the citation `lexical_support` score produced identical answers
(temperature 0). Generation latency varied between runs (p50 1.98 s and 6.26 s) depending on
other load on the machine; treat single-run generation latency as indicative only.

`lexical_support` on that run: mean 0.71; 27% of citations below 0.5. It flagged the two
known-wrong citations (q18: 0.00, q20: 0.25) and the wrong answer q19 (0.29), but also scored
correct cross-lingual or paraphrased answers low (q22, an English answer citing the French
source: 0.33). It is a triage signal, not a verifier.

## 2026-11-29 — BEIR SciFact retrieval (`20261129T181546Z_scifact-retrieval`)

Config: `benchmarks/configurations/scifact-retrieval.toml`. Dataset: BEIR SciFact test split
(5,183 abstracts, 300 queries), downloaded from the BEIR distribution
(`scifact.zip`, SHA-256 `536e1444…0165`; dataset files fingerprint `3a716c7a…eaf3` in the
manifest). SciFact is licensed CC BY-NC 2.0 and is not redistributed here. Same machine as above.

Evaluation details that differ from the BEIR paper: rankings are at document level, built from
the top 30 chunk hits (first hit per document wins); documents are indexed as title + abstract
with the title also used as a contextual header; the lexical tokenizer has no stemming.

| Variant | nDCG@10 [95% CI] | Recall@10 | MRR@10 | p50 / p95 retrieval |
|---|---:|---:|---:|---:|
| bm25 | 0.665 [0.620, 0.711] | 0.781 | 0.637 | 200 / 347 ms |
| dense-bge-small | 0.719 [0.675, 0.762] | 0.840 | 0.684 | 32 / 37 ms |
| hybrid-rrf | 0.712 [0.670, 0.755] | 0.845 | 0.675 | 211 / 363 ms |
| hybrid-rrf-rerank (MiniLM-L6, depth 30) | 0.705 [0.663, 0.747] | 0.842 | 0.670 | 1,366 / 1,634 ms |
| hybrid-rrf-fixed128 (fixed 128-token chunks) | 0.723 [0.681, 0.765] | 0.853 | 0.687 | 325 / 621 ms |

Intervals are 95% bootstrap intervals over queries (5,000 resamples, seed 13), computed with
`scripts/compare_variants.py`. Paired differences in nDCG@10:

- vs bm25: dense +0.053 [+0.013, +0.094], hybrid +0.047 [+0.023, +0.071], hybrid-rerank
  +0.039 [+0.007, +0.073], fixed128 +0.057 [+0.034, +0.082]. All exclude zero.
- vs dense: hybrid −0.006 [−0.034, +0.021], hybrid-rerank −0.014 [−0.042, +0.015], fixed128
  +0.004 [−0.023, +0.031]. None is distinguishable from zero on 300 queries.

Observations:

- For orientation, the BM25 baseline commonly cited for SciFact in BEIR is 0.665 nDCG@10
  (Thakur et al., 2021, as reproduced in later papers' tables; we did not check it against the
  original table). Our BM25 matches it, but the setups differ, so this is a sanity check, not a
  reproduction.
- The general-domain MS MARCO MiniLM cross-encoder did not improve scientific-claim retrieval
  and added about 1.1 s per query on CPU. A domain-appropriate or larger reranker
  (e.g. `BAAI/bge-reranker-base`) is the next thing to try.
- Hybrid did not beat dense here, unlike the identifier-heavy smoke queries. Whether fusion helps
  depends on the query distribution; the router experiments on the roadmap target exactly this.
- **BM25 latency is the main engine bottleneck.** The sparse stage took 183 ms p50 with 7,585
  chunks and 304 ms with 12,912 chunks, because statistics and postings are aggregated in SQL on
  every query (ADR 0002). Dense search over the in-memory store took 12–18 ms.
- **Indexing throughput is bounded by ONNX inference**: 790 s for 7,585 chunks (9.6 chunks/s).
  Profiling 300 documents showed 94% of ingestion time inside `onnxruntime` and about 3.5% in
  parsing, chunking and SQLite writes. A 96-document probe ran at 7.8 docs/s with batch size 32
  and 9.1 docs/s with batch size 8; the thread count made no difference. FastEmbed serves this
  model as an int8-quantized export, which may run slowly on this CPU generation; not
  investigated further.
- Process memory after indexing was about 1.6 GB (RSS, includes the model and the in-memory
  vector store); peak working set over the whole run was 2.9 GB.

## 2026-11-30 — BM25 at scale and incremental index

Machine idle (about 6% CPU). Corpus: SciFact repeated 1, 4 and 13 times with a unique suffix
token per copy, hashing embedder (only the sparse stage and ingestion are timed). Raw results are
in `benchmarks/reports/20261130_bm25-scale/`. The repeated corpus keeps the vocabulary fixed
(54k terms), so posting lists are longer than in a real corpus of the same size and the latencies
are pessimistic.

Cached in-memory index versus the previous per-query SQL aggregation (before deltas):

| Chunks | Postings | Build | Cached p50 / p95 | SQL p50 / p95 | Identical |
|---:|---:|---:|---:|---:|---:|
| 7,589 | 0.78M | 1.2 s | 0.63 / 0.87 ms | 183 / 336 ms | 300/300 |
| 30,356 | 3.1M | 4.7 s | 1.23 / 1.78 ms | 797 / 1,452 ms | 300/300 |
| 98,657 | 10.2M | 16.3 s | 3.13 / 5.23 ms | 3,010 / 5,501 ms | 300/300 |

Findings:

- **Ingestion was quadratic.** 36, 46 and 112 ms per document at 1x, 4x and 13x (7,528 s for
  67k documents). A per-phase profile showed parsing, embedding and the vector store flat at
  about 1.4 ms per document and the SQLite write growing linearly. `EXPLAIN QUERY PLAN` showed
  `SELECT id FROM chunks WHERE collection = ? AND document_id = ?` using `chunks_collection`,
  i.e. scanning every chunk of the collection on every document write. Forcing
  `chunks_document` (`INDEXED BY`) brought 13x ingestion to 1,222 s (18 ms per document). The
  remaining SQLite cost (about 13 ms per document) is flat; batching documents per transaction
  was not tried.
- **The rebuild after a write was the next bottleneck** (17 s at 99k chunks). At 4x, reading the
  snapshot took 2.8 s, converting rows 0.45 s and building the arrays 1.65 s; a bare SQLite scan
  of the postings takes 0.5-0.7 s. Reading with `group_concat` per term (5.5 s) or a rowid join
  (8.3 s) was not faster, so a faster full rebuild would gain 2-3x at most. Writes made through
  the engine are now applied as deltas instead (ADR 0002 update).
- **Ties depended on query term order.** Theoretically equal scores differed in the last bit
  depending on summation order, so tie-breaking by chunk ID did not hold and the SQL comparison
  in tests was fragile. Scores are now summed in sorted term order and the reference uses the
  same arithmetic; the maximum score difference against SQL is 0.0.

Incremental index (200 single-document writes, each followed by a query; 50 queries checked
against SQL afterwards):

| Chunks | Query p50 / p95 | Query after write p50 / p95 / max | Rebuilds | Identical after writes |
|---:|---:|---:|---:|---:|
| 7.9k | 0.88 / 1.25 ms | 2.2 / 5.8 / 10 ms | 0 | 50/50 |
| 99k | 4.94 / 8.16 ms | 6.1 / 10.9 / 14 ms | 0 | 50/50 |

Plain query latency rose from 3.1 to 4.9 ms p50 at 99k chunks because term weights are now
computed at query time (the average length changes with every write). A single-document
`ingest_sources` call took 27 ms p50 at 99k chunks; part of that is `get_collection`, which
counts all chunks of the collection on every call. Peak memory during the initial build is still
about 3.7 GB at 99k chunks (the snapshot is materialized as Python objects).

## 2026-12-03 — BM25 snapshot read and ingestion transactions

Synthetic collection (99k chunks, 9.06M postings, Zipf vocabulary of 55k terms; scratch scripts,
not committed), Windows 11, Python 3.14:

| Snapshot read | Build | Peak RSS above start | Held after build |
|---|---:|---:|---:|
| Rows `(term, chunk_id, tf)` materialized (before) | 19.5 s | +2,977 MB | +1,807 MB |
| Temporary position table joined in SQLite | 25.1 s | +157 MB | +149 MB |
| One row per term, `group_concat` of IDs and tfs | 8.3 s | +195 MB | +158 MB |

All three produce bitwise-identical arrays. The join is slower because every posting costs a
B-tree lookup by text key. With `group_concat`, splitting and mapping IDs runs in C through
`str.split`, `map` and `np.fromiter`; a bare scan returning `(chunk_id, tf)` rows already takes
5.5 s, so this is close to the floor without persisting the arrays. The 2026-11-30 note found
`group_concat` no faster at 4x; there the rows were still converted one by one in Python.

Ingestion: at the same scale, `replace_document` for a two-chunk document with 220 postings takes
2.4 ms in its own transaction and 2.1 ms when 200 documents share one transaction with a savepoint
each. WAL with `synchronous = NORMAL` already avoids a sync per commit, so batching would save
about 12% of the SQLite share at the cost of a more complex commit path; it was not adopted. The
13 ms per document noted on 2026-11-30 (SciFact documents) was not reproduced with these synthetic
documents; the SciFact rerun below gives the end-to-end figure.

SciFact rerun (`scripts/bench_bm25.py --replicas 1 13`, results in
`benchmarks/reports/20261203_bm25-snapshot/`):

| Chunks | Postings | Build (before → after) | Process peak (before → after) | Identical rankings |
|---:|---:|---:|---:|---:|
| 7.9k | 0.8M | 1.3 s → 1.3 s | — → 128 MB | 300/300 |
| 99k | 10.2M | 17.6 s → 13.1 s | 3,745 MB → 518 MB | 300/300, 50/50 after writes |

The gain in time is smaller than on the synthetic set; the memory gain holds. Query latency is
unchanged (5.05 / 9.42 ms p50 / p95 at 99k). Ingestion took 1,629 s for 67k documents
(24 ms per document) against 1,312 s on 2026-11-30, with no change to the ingestion path between
the runs; run-to-run variance on this machine is that large, so no conclusion is drawn.

`get_collection` counting on every call was already fixed (existence checks skip the counts).

## 2026-12-03 — Benchmark suite `retrieval-v1` (`20261203T183644Z_retrieval-v1`)

Suite: `benchmarks/suites/retrieval-v1.toml`, commit 51dc877 (clean tree). Six datasets, full
corpora and query sets, every dataset matching its catalog fingerprint. Document-level ranking
from the top 30 chunk hits; default chunking. English sets use bge-small-en-v1.5 and the
MiniLM-L6 reranker; MIRACL uses potion-multilingual-128M and no reranker.

nDCG@10, the mean of the per-query scores (the report's own summary rounds a four-decimal
aggregate again, so it shows SciFact hybrid as 0.713 and ArguAna BM25 as 0.417):

| Dataset | Queries | bm25 | dense | hybrid | hybrid-rerank |
|---|---:|---:|---:|---:|---:|
| SciFact | 300 | 0.665 | 0.719 | 0.712 | 0.705 |
| NFCorpus | 323 | 0.299 | 0.344 | 0.359 | 0.368 |
| ArguAna | 1,406 | 0.418 | 0.599 | 0.548 | 0.427 |
| SCIDOCS | 1,000 | 0.147 | 0.198 | 0.190 | 0.177 |
| MIRACL sw | 482 | 0.422 | 0.201 | 0.368 | - |
| MIRACL yo | 119 | 0.505 | 0.286 | 0.422 | - |
| Macro average | | 0.409 | 0.391 | 0.433 | 0.419 (4 sets) |

Against BM25 (paired bootstrap interval of the per-query difference, Holm-adjusted randomization
p over all 16 comparisons):

- English: all 12 comparisons favour the dense-based variant; 11 are significant. The exception is
  hybrid-rerank on ArguAna (+0.010, [-0.010, +0.029], p = 0.32). ArguAna asks for the best
  counter-argument to a given argument; a cross-encoder trained on MS MARCO question relevance
  ranks the reranked hybrid list almost back to BM25 quality. The reranker helps only on NFCorpus
  (+0.009 over hybrid), and costs about 1-2 s per query on this CPU.
- Dense beats hybrid on SciFact, ArguAna and SCIDOCS, hybrid wins on NFCorpus; the differences
  between them are small next to their gap over BM25.
- Swahili and Yoruba: BM25 is far ahead of dense (-0.221 and -0.219) and of hybrid (-0.054,
  -0.083). The static multilingual embeddings are the weak part; RRF fusion with a much weaker
  ranker costs BM25 quality. Yoruba's 119 queries give wide intervals ([-0.147, -0.020] for
  hybrid), but every comparison is significant.

Reproducibility: the SciFact and NFCorpus results of an earlier, aborted run of the same suite
(commit e290b80) are identical query by query to this run for all four variants
(`benchmark compare`, "Identical: yes"). That run stopped on ArguAna, where six queries exceeded the
engine's 4,000-character query limit; the runner now truncates them and records the count.

Notes:

- One MIRACL document per language (Swahili 47926#0, Yoruba 18041#0) was rejected as a Windows
  executable, so 131,923 and 49,042 documents were indexed. Neither appears in the dev-split
  relevance judgments. (Corrected 2026-12-04: both are short text passages that begin with "MZ",
  which format detection mistakes for an executable header; they are not binary.)
- Latencies are not comparable with earlier entries: the suite ran at Idle priority while test
  suites ran on the same machine. Indexing SCIDOCS (25,657 documents, 31,445 chunks) took 2,777 s.

## 2026-12-04 — Chunking on long documents (`20261203T214130Z_chunking-v1`)

Suite: `benchmarks/suites/chunking-v1.toml`, commit c07530a (clean tree). Qasper test split
(catalog fingerprint matches): 416 NLP papers as Markdown, 1,310 questions with text evidence;
5,138 of 5,281 evidence passages were located in the extracted text (the rest are section titles)
and 1,309 questions have at least one. Nine chunkings, each one index, searched with BM25, dense
(bge-small-en-v1.5) and hybrid (RRF), within the question's paper (`document`) and across all
papers (`corpus`). Metric: share of the evidence text inside the first B tokens of retrieved
chunks, best annotator. Baseline: the engine's default, recursive 256 tokens, hybrid, document
scope. Values are means of the per-query scores.

Evidence recall, document scope, hybrid retrieval (dense in parentheses at 1,024):

| Chunking | @256 | @512 | @1024 | @2048 | hit@1024 |
|---|---:|---:|---:|---:|---:|
| fixed 128 | 0.324 | 0.506 | 0.699 (0.694) | 0.860 | 0.791 |
| fixed 256 | 0.303 | 0.473 | 0.662 (0.657) | 0.860 | 0.726 |
| fixed 512 | 0.219 | 0.393 | 0.604 (0.595) | 0.822 | 0.658 |
| recursive 256 (default) | 0.355 | 0.534 | 0.726 (0.720) | 0.890 | 0.782 |
| recursive 256, no headers | 0.353 | 0.529 | 0.725 (0.713) | 0.881 | 0.780 |
| sentence 256 | 0.301 | 0.483 | 0.674 (0.677) | 0.871 | 0.733 |
| paragraph 256 | 0.354 | 0.533 | 0.727 (0.721) | 0.890 | 0.782 |
| structure 256 | 0.419 | 0.585 | 0.753 (0.762) | 0.900 | 0.801 |
| structure 512 | 0.368 | 0.539 | 0.719 (0.734) | 0.883 | 0.755 |

Against the baseline at 1,024 tokens (53 comparisons, Holm-adjusted):

- Structure 256 is the only chunking that beats the default: dense +0.035 [+0.015, +0.056],
  hybrid +0.027 [+0.012, +0.043]. Its advantage is largest when the budget is small (+0.064 at
  256 tokens, hybrid) and shrinks to +0.010 at 2,048. Chunks that follow section boundaries carry
  one topic each, so the first few hits waste less of the budget.
- Not distinguishable from the default: paragraph 256 (+0.001; the recursive splitter cuts at
  paragraphs first, so the chunks are nearly the same), recursive without contextual headers
  (-0.001 hybrid; headers help BM25 by +0.010 but not the dense-based modes), recursive dense
  (-0.006), structure 512 dense and hybrid.
- Worse: every fixed-size chunking (smaller is better: 128 > 256 > 512 at equal budget, since a
  large chunk spends the budget on text around the evidence), and sentence chunks (-0.052 hybrid).
- BM25 is 0.05-0.10 below dense and hybrid for every chunking. Dense and hybrid are within 0.015
  of each other for every chunking; dense is slightly ahead with structure chunks.
- Corpus scope: evidence recall falls to 0.13-0.25 for every chunking (hybrid structure 256 best
  at 0.253, against 0.241 for the default). Finding the paper is the bottleneck: the right paper
  is in the top 10 for 50% of the questions with hybrid retrieval (hit@1 0.27-0.29), because the
  questions say "their model" or "the dataset" without naming the paper. These are questions for
  one paper, not for a library; the document scope is the meaningful one for chunking.

Decision: the default chunking stays `recursive` for now. Structure chunking needs headings
(without them the whole document is one section, packed much as recursive chunking packs it), so
the gain applies to sectioned documents. Chunking settings shape the index, so changing the
default means re-ingesting existing collections. The configuration guide now recommends
`structure` for sectioned documents; reconsider the default after measuring structure chunks on
the short BEIR documents.

Notes: indexing took 613-1,036 s per chunking (416 documents, 4,229-16,475 chunks). The suite's
own summary prints the 54 results as columns of one row; read `suite.json` or this table instead.

## 2026-12-04 — Query routing, offline (`20261203T183644Z_retrieval-v1`)

`scripts/routing_analysis.py` on the retrieval-v1 suite report, router thresholds at their defaults
(fixed before this evaluation: lookups of at most 4 words with an identifier or quotes go to
sparse, queries of at least 32 words to dense, the rest to hybrid). Each query is scored by the
mode the router picks, which is exact because all modes ran on the same index. nDCG@10:

| Benchmark | Routed sparse / dense / hybrid | hybrid | auto | auto - hybrid [95% CI] | p (Holm) | oracle |
|---|---|---:|---:|---|---:|---:|
| SciFact | 0 / 0 / 300 | 0.712 | 0.712 | +0.000 | 1.000 | 0.805 |
| NFCorpus | 1 / 0 / 322 | 0.359 | 0.358 | -0.000 [-0.001, +0.000] | 1.000 | 0.399 |
| ArguAna | 0 / 1406 / 0 | 0.548 | 0.599 | +0.051 [+0.038, +0.066] | <0.001 | 0.676 |
| SCIDOCS | 3 / 0 / 997 | 0.190 | 0.189 | -0.000 [-0.000, +0.000] | 1.000 | 0.242 |
| MIRACL sw | 1 / 0 / 481 | 0.368 | 0.368 | +0.000 | 1.000 | 0.492 |
| MIRACL yo | 0 / 0 / 119 | 0.422 | 0.422 | +0.000 | 1.000 | 0.623 |

- Only ArguAna changes: every query is a whole argument (long), so all go to dense, the best mode
  there. Nowhere does routing lose measurably.
- The rules almost never fire elsewhere: these benchmarks have few identifier lookups and few long
  queries. The large gap to the oracle (for example 0.805 against 0.712 on SciFact) shows that the
  best mode varies from query to query, but not in a way the query's form predicts.
- BM25 is the best mode on MIRACL Swahili and Yoruba, and the router does not pick it: what makes
  BM25 win there is the weak embedding model, not the query.

Decision: `hybrid` stays the default; `auto` is available and helps where queries are long
paragraphs (as in ArguAna) or identifier lookups.

## 2026-12-04 — Adaptive retrieval depth (`20261204T004310Z_qasper-depth`)

Config: `benchmarks/configurations/depth/qasper-depth.toml`, commit 85c21bd (clean tree). Qasper,
document scope, one index (recursive 256-token chunks, bge-small-en-v1.5), hybrid retrieval,
1,309 questions with evidence. `evidence_returned`: the share of the evidence text inside the hits
each variant returns, and what those hits cost in tokens.

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|
| top 3 | 3.00 | 613 | 0.593 | 0.653 |
| top 5 | 5.00 | 1,018 | 0.728 | 0.784 |
| top 8 | 7.95 | 1,618 | 0.849 | 0.886 |
| top 12 | 11.76 | 2,383 | 0.929 | 0.953 |
| adaptive, ratio 0.7 | 3.71 | 755 | 0.649 | 0.701 |
| adaptive, ratio 0.5 | 6.35 | 1,287 | 0.767 | 0.814 |
| adaptive, ratio 0.3 | 9.21 | 1,867 | 0.869 | 0.901 |
| rerank, top 5 | 5.00 | 1,011 | 0.772 | 0.826 |
| rerank, adaptive 0.5 | 3.55 | 710 | 0.626 | 0.688 |

Adaptive variants return up to 12 hits, at least 2. Paired comparisons of evidence recall
(`benchmark compare`, unadjusted):

- Adaptive depth lies on the fixed-depth curve. Each adaptive variant finds more than the fixed
  depth below it and less than the one above, in proportion to the tokens it returns: ratio 0.5
  against top 5 gains +0.039 [+0.022, +0.057] for +268 tokens (+0.14 per 1,000 tokens), while
  going from top 5 to top 8 gains +0.20 per 1,000 tokens. Ratio 0.7 against top 3 (+0.39 per
  1,000) is close to the top 3 → top 5 step (+0.33), and ratio 0.3 against top 8 (+0.08) is below
  top 8 → top 12 (+0.10). The relevance signals (dense similarity, or the reranker score) do not
  say where the evidence stops any better than rank does.
- The reranker (MiniLM-L6, depth 30) helps here: at five hits, +0.044 [+0.024, +0.066] evidence
  recall for the same tokens (p < 0.001), at about 0.73 s more per query (p50 784 against 58 ms).
  On the BEIR suite it mostly did not; within one long document, ordering passages matters more
  than finding documents.

Decision: adaptive depth stays off by default; `top_k` is the better control of the
evidence/cost trade-off. Reranking stays opt-in for its latency, with this result noted in the
configuration guide.

## 2026-12-04 — Context allocation (`20261204T014009Z_qasper-context`)

Config: `benchmarks/configurations/context/qasper-context.toml`, commit ae23e23 (clean tree).
Qasper, one index (recursive 256-token chunks, bge-small-en-v1.5; 9,356 chunks, indexed in
828 s), hybrid retrieval of 20 hits, within the question's paper (`document`) and across all
papers (`corpus`), 1,309 questions with evidence. Every variant assembles its context from the
same hits; the metric is the share of the evidence text inside that context at a budget of B
tokens (best annotator). Values are means of the per-query scores.

Document scope:

| Variant | @512 | @1024 | @2048 | hit@1024 | hit@2048 | items@1024 |
|---|---:|---:|---:|---:|---:|---:|
| default (cap 3, whole chunks) | 0.523 | 0.593 | 0.593 | 0.653 | 0.653 | 3.0 |
| no cap | 0.525 | 0.722 | 0.889 | 0.776 | 0.921 | 5.3 |
| extractive, lexical, w 0.3 | 0.456 | 0.677 | 0.886 | 0.759 | 0.925 | 11.4 |
| extractive, lexical, w 0 | 0.410 | 0.638 | 0.874 | 0.720 | 0.924 | 12.7 |
| extractive, lexical, w 0.6 | 0.516 | 0.725 | 0.890 | 0.784 | 0.927 | 8.9 |
| extractive, dense, w 0.3 | 0.489 | 0.684 | 0.876 | 0.791 | 0.945 | 12.0 |

Corpus scope, evidence recall at 512 / 1,024 / 2,048: default 0.157 / 0.218 / 0.258, no cap
0.157 / 0.238 / 0.305, lexical w 0.6 0.157 / 0.244 / 0.310, the other compression variants lower.

Paired comparisons (no cap against the default, each compression variant against no cap; paired
bootstrap interval, randomization test Holm-adjusted over the 10 comparisons per metric and
budget):

- The cap. Inside one paper every hit comes from the same document, so a cap of 3 stops the
  context at three chunks (about 610 tokens) whatever the budget. Without it, evidence recall is
  +0.129 [+0.113, +0.145] at 1,024 tokens and +0.296 [+0.273, +0.319] at 2,048 (p < 0.01); at 512
  tokens three chunks already fill the budget and the two are equal. Across papers the cap also
  costs evidence (+0.020 at 1,024 and +0.047 at 2,048 without it), but Qasper's questions have
  their evidence in one paper, so this benchmark cannot show what diversity is worth for
  questions that need several sources.
- Compression. No setting puts more evidence into the same budget. The prespecified lexical
  scorer with rank weight 0.3 loses -0.069 [-0.088, -0.049] at 512 and -0.045 at 1,024 (both
  p < 0.01) and is equal at 2,048; without the rank prior (w 0) it loses more. With w 0.6 the
  rank prior dominates, the selection is close to whole leading chunks, and the differences are
  within ±0.01 at every budget. The dense scorer loses recall (-0.036, -0.038, -0.013) although it
  half-covers some passage more often at 2,048 tokens (hit +0.024 [+0.011, +0.037]): it spreads
  the budget over more chunks (15.8 at 2,048) and keeps the sentences closest to the question,
  but Qasper's evidence is whole paragraphs, and the sentences of a paragraph that do not echo
  the question are left out.

Decision: the per-document cap no longer applies when all hits come from one document (the
"no cap" rows above are what the default now gives inside one document); across documents it
stays at 3 until a multi-source benchmark can measure it. Compression stays off by default, and
`compression_rank_weight` stays at 0.3: the sensitivity check found no weight that helps, so
there is nothing to tune it towards.

## 2026-12-04 — Entailment citation checking (`20261204T030301Z_entailment-scifact`)

`scripts/entailment_benchmark.py`, commit 68790fe (clean tree). SciFact release (SHA-256 pinned,
CC BY-NC 2.0): every (claim, cited abstract) pair of the labelled splits is a citation to check,
919 train and 339 dev pairs (dev: 138 SUPPORT, 71 CONTRADICT, 130 NEI, where NEI abstracts were
cited for the claim but give no evidence). Each checker scores the claim (hypothesis) against the
abstract (premise, with its title). Thresholds were chosen on train for the best balanced accuracy
(SUPPORT accepted against CONTRADICT and NEI flagged) and applied to dev; intervals are bootstraps
over claims. Model revisions are pinned in the manifest.

| Checker (dev) | Supported AUROC | vs lexical | Threshold | SUPPORT accepted | CONTRADICT flagged | NEI flagged | Contradiction AUROC | Time |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| lexical support | 0.753 | | 0.50 | 0.710 | 0.451 | 0.777 | | 0.3 s |
| xsmall, whole abstract | 0.769 | +0.016 [-0.049, +0.083] | 0.014 | 0.681 | 0.690 | 0.731 | 0.748 | 280 s |
| xsmall, 2-sentence windows | 0.839 | +0.086 [+0.030, +0.146] | 0.088 | 0.688 | 0.775 | 0.861 | 0.804 | 436 s |
| MiniLM2-L6, windows | 0.805 | +0.052 [-0.003, +0.110] | 0.047 | 0.768 | 0.606 | 0.669 | 0.747 | 499 s |
| small, windows | 0.842 | +0.089 [+0.037, +0.146] | 0.011 | 0.717 | 0.690 | 0.785 | 0.790 | 654 s |
| base, windows | 0.845 | +0.091 [+0.036, +0.146] | 0.010 | 0.659 | 0.789 | 0.831 | 0.858 | 1,294 s |
| xsmall, rationale sentences only | 0.828 | +0.075 [+0.016, +0.135] | 0.014 | 0.746 | 0.775 | 0.715 | 0.874 | 220 s |

Time is for all 1,258 pairs on 12 logical CPUs. xsmall, small and base are
`cross-encoder/nli-deberta-v3-*`.

- Sentence windows matter more than model size. Scoring the whole abstract as one premise is no
  better than lexical support (+0.016, not significant); the best of its two-sentence windows is
  +0.086 for the same model. NLI models are trained on one-sentence premises, and an abstract's
  supporting statement is usually one or two of its sentences.
- Larger models do not separate supported citations better: small (+0.003) and base (+0.006) are
  within noise of xsmall, at 1.5 and 3 times the time. Base is better at spotting contradictions
  (contradiction AUROC 0.858 against 0.804) but is not the default for that alone.
- Lexical support flags only 45% of contradicted citations at its best threshold: a contradicting
  abstract uses the claim's words. The entailment check flags 78% of them and 86% of no-evidence
  ones, while accepting 69% of supported citations (lexical 71%).
- The thresholds are low (0.01-0.09): these models give technical premises small entailment
  probabilities even when they support the claim, so 0.5 accepts only half of the supported
  citations (balanced accuracy 0.726 against 0.760 at the train-chosen threshold).
- The oracle-like `rationale` row scores only the sentences annotators marked as evidence; it is
  not available at query time, and the windows do as well (0.839 against 0.828).

Decision: default model `cross-encoder/nli-deberta-v3-xsmall`, premise `sentences` with windows of
2, threshold 0.09 (the train-chosen 0.0876, rounded; dev results are identical). The check stays
opt-in: it downloads about 290 MB and adds about 0.35 s per citation on CPU. `enforce` stays off by
default, since about three in ten supported citations fall below the threshold. These are claims
written by experts, not answers from a generation model; answers may differ.

## 2026-12-04 — Multilingual transformer encoder (`20261204T054510Z_multilingual-v2`)

Suite: `benchmarks/suites/multilingual-v2.toml`, commit 5a490aa (clean tree). MIRACL Swahili and
Yoruba, full corpora, dev split, both matching their catalog fingerprints; the retrieval-v1
settings (document-level ranking from the top 30 chunk hits, default chunking). New variants use
`intfloat/multilingual-e5-small` (MIT, 384 dimensions), which fastembed does not list: it is
loaded from the ONNX export in its repository with mean pooling (`embedding.pooling = "mean"`,
`dimension = 384`) and the prefixes `query: ` / `passage: `. The BM25 and potion variants are
rerun in the same suite so that every comparison is paired.

| Variant | Swahili nDCG@10 | Recall@10 | Yoruba nDCG@10 | Recall@10 | Macro nDCG@10 |
|---|---:|---:|---:|---:|---:|
| bm25 | 0.422 | 0.555 | 0.505 | 0.674 | 0.464 |
| dense-potion | 0.201 | 0.280 | 0.286 | 0.389 | 0.243 |
| hybrid-potion | 0.368 | 0.520 | 0.422 | 0.641 | 0.395 |
| dense-e5 | **0.681** | **0.784** | 0.460 | 0.653 | 0.571 |
| hybrid-e5 | 0.610 | 0.758 | **0.633** | **0.824** | **0.621** |

The BM25 and potion variants reproduce retrieval-v1 exactly, query by query (`benchmark compare`,
"Identical: yes" for all six).

Paired comparisons (bootstrap interval of the per-query nDCG@10 difference; randomization p,
Holm-adjusted over the suite's eight comparisons against BM25):

- Swahili: dense-e5 +0.259 [+0.224, +0.295] and hybrid-e5 +0.188 [+0.167, +0.210] over BM25,
  both p < 0.001. Dense beats hybrid by 0.072 [0.047, 0.097] (p < 0.001, unadjusted): with an
  encoder this much better than BM25, fusion pulls it down.
- Yoruba: hybrid-e5 +0.128 [+0.076, +0.182] over BM25 (p < 0.001); dense-e5 -0.045
  [-0.134, +0.045] (p = 0.33), not distinguishable. Hybrid beats dense by 0.173
  [0.109, 0.238] (p < 0.001, unadjusted). Yoruba is a much smaller language in e5's training
  data, and lexical matching still carries half the signal.
- The potion results repeat retrieval-v1: both potion variants lose to BM25 on both languages.

Cost on this CPU: indexing with e5 took 5,417 s for Swahili (125,193 chunks, 23 chunks/s) and
3,245 s for Yoruba (48,396 chunks, 15 chunks/s), against 929 s and 315 s for the BM25 and potion
index (about 135-155 chunks/s). Query latency is similar: p50 257 ms (dense e5) against 196 ms
(BM25) on Swahili. The suite ran at normal priority,
with other work on the machine for part of the run, so the latencies are indicative.

Decision: the configuration guide recommends e5-small with hybrid retrieval for multilingual
collections. It is the only variant that beats BM25 on both languages, and the one that loses
least where it is not best (Swahili, -0.072 against dense). The caveat is indexing time. The
default embedding model stays `BAAI/bge-small-en-v1.5`: changing it would re-index every
collection, and English is where most users start.

## 2026-12-04 — Answer quality on Qasper (`20261204T112356Z_qasper-answers`)

Config: `benchmarks/configurations/answers/qasper-answers.toml`. Dataset `qasper-qa` (Qasper
test split from the pinned archive, including the 79 questions every annotator marked
unanswerable), a stratified sample of 300 questions (seed 13): all 79 unanswerable and 221
answerable. Each question is asked about its own paper (document scope; the paper is the only
candidate, so the retrieval metrics are trivially 1.0). bge-small-en-v1.5, recursive chunks of
256 tokens (416 papers, 9,356 chunks), hybrid retrieval with top_k 8, the default context budget
(mean 1,466 context tokens), temperature 0, at most 256 answer tokens. Citations are checked with
the entailment model (xsmall, threshold 0.09) without enforcing it. Generation ran through
Ollama 0.40.19 on the machine's GPU (AMD Radeon RX 6600 XT, 8 GB, Vulkan); everything else ran
on the CPU.

| Metric | qwen2.5:3b | qwen2.5:7b | 7b − 3b [95% CI] | p |
|---|---:|---:|---:|---:|
| Token F1 (answerable) | 0.252 | 0.262 | +0.009 [−0.012, +0.031] | 0.39 |
| Contains answer (answerable) | 0.403 | 0.480 | +0.077 [+0.023, +0.131] | 0.010 |
| Contains answer, when it answered | 0.456 | 0.530 | | |
| Exact match | 0.000 | 0.000 | | |
| False abstention (answerable) | 11.8% | 9.5% | −2.3 pp [−6.3, +1.8] | 0.38 |
| Correct abstention (unanswerable) | 51.9% | 59.5% | +7.6 pp [−2.5, +17.7] | 0.23 |
| Answers without citations (answerable) | 65.2% | 0.9% | | |
| Citation validity | 96.2% | 97.8% | | |
| Entailed citations | 40.4% | 43.8% | | |
| Mean lexical support of citations | 0.50 | 0.57 | | |
| Generation p50 / p95 | 5.1 / 6.2 s | 13.0 / 19.5 s | | |

Intervals: paired bootstrap; p: paired randomization test (`glassrag benchmark compare
--metric ...`), not adjusted. A difference of one unanswerable question is 1.3 points.

- The 7B model contains the reference answer more often, and the difference holds on the paired
  test. Token F1 barely moves: both models answer in sentences while Qasper's references are
  short extracts or free-form phrases written by annotators, so F1 mostly measures length and
  wording. Exact match is 0 for both for the same reason.
- Citation compliance is the clearest difference. qwen2.5:3b answered 144 of the 221 answerable
  questions without any citation marker (status `unsupported`), against 2 for qwen2.5:7b. The
  prompt asks for source numbers in brackets after each statement; the small model follows the
  format only part of the time.
- Both models decline only about half of the unanswerable questions. For the rest they answer
  anyway. Neither declines often on answerable questions (10-12%).
- Fewer than half of the cited sentences are entailed by their sources for either model. On the
  SciFact claims the checker accepted 69% of supported citations, so part of this gap is the
  checker, but it also matches the low lexical support (0.50-0.57).
- Reproducibility: the 3B results of the first run (`20261204T084615Z_qasper-answers`) are
  identical query by query to this run (`benchmark compare`, "Identical: yes" on token F1,
  containment and abstention).

The first run used `qwen3:4b` with `generation.think = false` as the second model. The installed
tag is a thinking-only build (its chat template always opens `<think>`), so Ollama could not turn
the reasoning off: it appeared in the answer ("Okay, let me tackle this question...") and used
up the 256 tokens. That variant scored token F1 0.093, 99.6% of answers without citations and no
abstentions, which measures the configuration, not the model. With thinking on it needs about a
minute per answer on this GPU, so the rerun used qwen2.5:7b instead. The first report is kept
because it contains the reproduced 3B results.

Both reports were produced from a worktree whose dataset and model cache directories were links
to the main checkout; the manifests' resolved paths were rewritten to the relative paths a normal
run records. No measured value was changed.

## 2026-12-04 — Multi-step retrieval on HotpotQA (`20261204T190017Z_hotpotqa-multistep`)

Config: `benchmarks/configurations/multihop/hotpotqa-multistep.toml`. Dataset `hotpotqa`
(HotpotQA distractor dev set from the pinned file, CC BY-SA 4.0): the context paragraphs of all
7,405 questions pooled into one corpus of 66,635 paragraphs, each question judged against its two
supporting paragraphs. A sample of 500 questions (seed 13: 394 bridge, 106 comparison), each
searching the whole corpus. bge-small-en-v1.5, hybrid retrieval, top_k 10, document-level
ranking. Each model ran once with single-step retrieval and once with multi-step retrieval
(`max_steps` 2, so at most one follow-up query; quota merge, `follow_up_k` 3), where the same
model writes the follow-up query (temperature 0, at most 48 tokens) and then the answer
(temperature 0, at most 64 tokens). Generation ran through Ollama 0.40.19 on the GPU (Radeon RX
6600 XT); everything else on the CPU. The whole run took 5 h 14 min.

complete@k is 1 when both supporting paragraphs are in the top k.

| Variant | complete@10 | complete@5 | Recall@10 | Contains answer | Token F1 | Retrieval p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|
| single-3b | 0.780 | 0.654 | 0.886 | 0.456 | 0.115 | 0.17 / 0.19 s |
| multi-3b | 0.794 | 0.674 | 0.893 | 0.456 | 0.117 | 1.5 / 2.1 s |
| single-7b | 0.780 | 0.654 | 0.886 | 0.540 | 0.136 | 0.17 / 0.20 s |
| multi-7b | 0.796 | 0.698 | 0.894 | 0.560 | 0.137 | 3.2 / 4.5 s |

Single-step retrieval does not use the model, so both single variants retrieve the same
passages.

| Multi − single [95% CI], p | qwen2.5:3b | qwen2.5:7b |
|---|---:|---:|
| complete@10 | +0.014 [+0.002, +0.028], 0.064 | +0.016 [+0.004, +0.030], 0.021 |
| complete@5 | +0.020 [−0.006, +0.046], 0.19 | +0.044 [+0.026, +0.064], <0.001 |
| Recall@10 | +0.007 [+0.001, +0.014], 0.064 | +0.008 [+0.002, +0.015], 0.021 |
| Contains answer | +0.000 [−0.026, +0.026], 1.0 | +0.020 [+0.002, +0.038], 0.053 |
| Token F1 | +0.002 [−0.004, +0.008], 0.42 | +0.002 [−0.002, +0.006], 0.31 |

Intervals: paired bootstrap; p: paired randomization test (`glassrag benchmark compare`), not
adjusted for the ten comparisons. For complete@10 the bootstrap interval excludes zero with the
3B model while p is 0.064: only 11 questions change, and the two tests treat so few changes
differently.

| By question type (`scripts/multihop_analysis.py`) | single | multi-3b | multi-7b |
|---|---:|---:|---:|
| complete@10, bridge (394) | 0.723 | 0.741 | 0.744 |
| complete@10, comparison (106) | 0.991 | 0.991 | 0.991 |
| complete@5, bridge | 0.581 | 0.619 | 0.635 |
| complete@5, comparison | 0.925 | 0.877 | 0.934 |

- Every change in complete@10 is on a bridge question: 9 gained and 2 lost with the 3B model,
  9 gained and 1 lost with the 7B model. Comparison questions name both entities, so the first
  round already finds both paragraphs for 105 of 106.
- The follow-up queries that helped name the bridge entity the first round had found: "Who owns
  the Circus Circus Hotel and Casino", "Morgan Paull Blade Runner author", "Capgemini employees
  2015". Twice the 7B model replied with the answer itself ("Charles J. Guiteau", "Billy J.
  Kramer"), which retrieved the paragraph about that person. Losses came from follow-ups about
  the wrong entity ("Dele Alli Tottenham Hotspur team") whose hits displaced a supporting
  paragraph from the first round.
- The 7B model stops more: it replied `NONE` for 345 questions (69%) and ran a follow-up for 155,
  against 129 and 370 for the 3B model (and one repeated query). Most follow-ups were for
  questions the first round had already answered completely (295 of 370 with 3B, 125 of 155 with
  7B). They rarely cost a supporting paragraph from the top 10, but with the 3B model they push
  the second comparison paragraph below rank 5 often enough to lower complete@5 on comparisons
  (0.925 to 0.877).
- The 7B model sometimes added `NONE` after a query ("Taipa island location query MACAU NONE");
  the parser keeps such replies as queries.
- With the 7B model answers contain the reference slightly more often (+2.0 points, p = 0.053);
  with the 3B model they do not change. Exact match is 0 and token F1 low for all variants: the
  models answer in sentences with citation markers, HotpotQA's references are a few words.
- Cost: one generation call per question, 1.3 s p50 with the 3B model and 3.3 s with the 7B model
  on this GPU, so retrieval p50 grows from 0.17 s to 1.5 and 3.2 s.

Development: prompt, merge and round count were chosen with `qwen2.5:3b` on 80 other dev
questions (seed 7, none in the evaluation sample) over a smaller corpus (their own paragraphs
plus 3,000 random ones); the evaluation sample was not looked at before this run. The first
prompt asked whether the passages already contain every needed fact; the model replied `NONE`
to all 80 questions (and to all 60 of a first smoke run). A two-line "Found: / Search:" format
stopped as often. The prompt that was kept says such questions usually need two facts from two
passages and asks which needed fact is missing. With it, complete@10 on the slice was 0.800
single-step, 0.775 with RRF over two rounds (+4/−6 questions) and 0.812 with the quota merge
(`follow_up_k` 2 or 3). A third round mostly rephrased the second query (0.812 and 0.800), so
`max_steps` defaults to 2.

The run used a worktree at commit `c2aa571` whose dataset and model cache directories were links
to the main checkout; the manifest's resolved paths were rewritten to the relative paths a normal
run records. No measured value was changed. Multi-step retrieval stays off by default.

## 2026-12-05 — Answerability check on Qasper (`20261205T074435Z_qasper-abstention`)

Config: `benchmarks/configurations/answers/qasper-abstention.toml`: the questions, retrieval,
context and generation settings of `qasper-answers.toml` (300 test questions, all 79
unanswerable; document scope; hybrid, top 8; temperature 0, 256 answer tokens; Ollama 0.40.19 on
the GPU) with `grounding.answerability_check = true`. Each variant is compared query by query
with the same model in `20261204T112356Z_qasper-answers`. Run from a worktree at `5c45c3b`.

| Metric | 3B off | 3B on | 7B off | 7B on |
|---|---:|---:|---:|---:|
| Correct abstention (79 unanswerable) | 51.9% | 94.9% | 59.5% | 74.7% |
| False abstention (221 answerable) | 11.8% | 65.2% | 9.5% | 15.4% |
| Contains answer (answerable) | 0.403 | 0.154 | 0.480 | 0.462 |
| Contains answer, when it answered | 0.456 | 0.442 | 0.530 | 0.545 |
| Token F1 (answerable) | 0.252 | 0.116 | 0.262 | 0.246 |
| Check p50 | | 4.6 s | | 9.8 s |
| Check + answer p50 / p95 | 5.1 / 6.2 s | 4.7 / 5.7 s | 13.0 / 19.5 s | 11.3 / 16.0 s |

| On − off [95% CI], p | qwen2.5:3b | qwen2.5:7b |
|---|---:|---:|
| Correct abstention | +0.430 [+0.317, +0.544], <0.001 | +0.152 [+0.076, +0.228], 0.001 |
| False abstention | +0.534 [+0.466, +0.597], <0.001 | +0.059 [+0.027, +0.095], 0.001 |
| Contains answer | −0.249 [−0.308, −0.195], <0.001 | −0.018 [−0.036, −0.005], 0.125 |
| Token F1 | −0.137 [−0.165, −0.109], <0.001 | −0.016 [−0.027, −0.007], 0.001 |

Intervals: paired bootstrap; p: paired randomization test, not adjusted.

- qwen2.5:7b: the check said NO to 89 questions, 57 unanswerable and 32 answerable; 63 of the 89
  had already been declined without it. It newly declined 12 unanswerable and 13 answerable
  questions, and only 3 of those 13 had been answered correctly. Answers that remained are
  slightly more often right (0.545 against 0.530 when it answered). Token F1 falls more clearly
  than containment because a declined answer scores 0 while a wrong one still gets partial
  credit.
- qwen2.5:3b: the check said NO to 216 of 300 questions, as on the dev split (64% of the
  answerable dev questions). The small model does not distinguish the two cases.
- Latency: with Ollama the answer call reuses the prompt the check has already processed
  (prompt caching), so the answer generation p50 fell from 13.0 s to 2.3 s for the 7B model,
  and the check carries the prompt processing (9.8 s p50). With the questions it declines,
  which skip the answer, a query took less time than without the check. A provider without
  prompt caching processes the context twice.
- Reproducibility: 67 of the 211 answers the 7B model gave after a YES differ in wording from the
  baseline run, although the prompt is identical (the 3B baseline had reproduced exactly between
  two runs without the check). The reused prompt cache changes the numbers slightly, and at
  temperature 0 that can change the output. Only one of them changed status, and containment on
  those answers moved by one question (103 to 102).

Development, on the Qasper dev split only (`qasper-qa-dev`, all 60 unanswerable and 100
answerable questions, seed 7): the best retrieval score separated unanswerable questions poorly
(AUROC 0.634 with the cross-encoder reranker, 0.579 dense, 0.499 BM25 over all 952 dev
questions), so no score gate. Repeating the abstain rule after the question declined many more
questions of both kinds (7B: 53/60 unanswerable but 41/100 answerable, containment 0.42 to 0.28).
The check prompt gave 36/60 and 18/100 with the 7B model (containment 0.42 to 0.40) and 57/60
and 64/100 with the 3B model; it was kept and run once on the test questions. Some questions
Qasper marks unanswerable read as answerable from the paper ("What is the performance of their
method?"), which caps correct abstention for any method. The check stays off by default.

## 2026-12-06 — Multi-step retrieval on MuSiQue (`20261206T054241Z_musique-multistep`)

Config: `benchmarks/configurations/multihop/musique-multistep.toml`. Dataset `musique`
(MuSiQue-Ans dev from the pinned mirror, CC BY 4.0): the paragraphs of all 2,417 questions pooled
into one corpus of 21,100 paragraphs, each question judged against its two to four supporting
paragraphs. A sample of 500 questions (seed 13: 270 2-hop, 154 3-hop, 76 4-hop), each searching
the whole corpus. Retrieval and generation as on HotpotQA (bge-small-en-v1.5, hybrid, top_k 10,
document-level ranking, quota merge with `follow_up_k` 3, temperature 0, 48 follow-up and 64
answer tokens). Each model ran with single-step retrieval and with multi-step retrieval at
`max_steps` 2 (the default) and 3. Generation ran through Ollama 0.40.21 on the GPU (Radeon RX
6600 XT). Run from the main checkout at `94c0a97`; it took 5 h 21 min, 25 min of it indexing.

complete@k is 1 when every supporting paragraph is in the top k.

| Variant | complete@10 | 2-hop | 3-hop | 4-hop | complete@5 | Recall@10 | Contains answer | Retrieval p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| single (either) | 0.228 | 0.341 | 0.143 | 0.000 | 0.150 | 0.585 | 0.120 / 0.162 | 0.07 / 0.08 s |
| multi2-3b | 0.238 | 0.363 | 0.136 | 0.000 | 0.156 | 0.592 | 0.144 | 1.4 / 2.0 s |
| multi3-3b | 0.240 | 0.367 | 0.136 | 0.000 | 0.160 | 0.591 | 0.142 | 1.8 / 3.3 s |
| multi2-7b | 0.246 | 0.367 | 0.156 | 0.000 | 0.162 | 0.595 | 0.166 | 2.2 / 3.1 s |
| multi3-7b | 0.248 | 0.370 | 0.156 | 0.000 | 0.166 | 0.597 | 0.166 | 2.3 / 4.2 s |

Single-step retrieval does not use the model, so both single variants retrieve the same passages;
their answers differ (contains answer 0.120 with 3B, 0.162 with 7B).

| Multi − single [95% CI], p | multi2-3b | multi3-3b | multi2-7b | multi3-7b |
|---|---:|---:|---:|---:|
| complete@10 | +0.010 [−0.004, +0.024], 0.27 | +0.012 [−0.006, +0.030], 0.27 | +0.018 [+0.008, +0.030], 0.004 | +0.020 [+0.008, +0.034], 0.002 |
| complete@5 | +0.006 [−0.012, +0.024], 0.65 | +0.010 [−0.010, +0.030], 0.42 | +0.012 [+0.000, +0.024], 0.11 | +0.016 [+0.004, +0.030], 0.037 |
| nDCG@10 | +0.007 [+0.001, +0.013], 0.021 | +0.007 [−0.000, +0.014], 0.061 | +0.008 [+0.004, +0.013], <0.001 | +0.009 [+0.005, +0.015], <0.001 |
| Contains answer | +0.024 [+0.004, +0.044], 0.034 | +0.022 [+0.002, +0.044], 0.062 | +0.004 [−0.006, +0.016], 0.73 | +0.004 [−0.006, +0.016], 0.73 |

Intervals: paired bootstrap; p: paired randomization test (`glassrag benchmark compare`), not
adjusted. A third round against two: +0.002 complete@10 for either model (one question, p = 1.0).

- One round rarely finds every paragraph: recall@10 is 0.585, but all supporting paragraphs are
  in the top 10 for 34% of the 2-hop, 14% of the 3-hop and none of the 4-hop questions (recall@10
  0.385 on those). The pooled corpus holds many paragraphs about the same entities, and later
  hops are about entities the question never names.
- qwen2.5:7b wrote a follow-up for 47 questions (9%) and replied `NONE` for the rest, as on the
  development slice. Those follow-ups are precise: 9 of the 47 completed a question and none
  lost one ("Ciudad Deportiva Nuevo Laredo owner", "Diana DeGarmo American Idol season",
  "Ibn Sina (Avicenna) lifespan"). 13 of the 47 were for questions already complete.
- qwen2.5:3b wrote a follow-up for 284 questions (57%), 77 of them already complete: 9 gained, 4
  lost with two rounds; 13 gained, 7 lost with three. Losses came from queries about another
  entity whose hits displaced a supporting paragraph ("Who played Veruca Salt in Willy Wonka",
  "What is the official state religion of Egypt"); some gains came from queries about a
  different person that still retrieved the needed paragraph ("Alf Clausen birth date").
- Gains are almost all on 2-hop questions (7B: 7 of 9; 3B: 7 of 9 gained, 1 of 4 lost). On 3-hop
  questions the 3B model gained 2 and lost 3. No variant completed a 4-hop question.
- With three rounds allowed, the 3B model ran a third round for 198 of its 284 questions and
  stopped on a repeated query for 43; the 7B model ran one for 18 of 47 and repeated 11. The
  third round changed one question for either model. The decision rule
  needed a measurable rise for both models, so `max_steps` stays 2.
- With the 3B model answers contain the reference 2.4 points more often (p = 0.034); with the 7B
  model they barely change. All answer scores are low: the models answer in sentences cut at 64
  tokens and exact match is 0.
- Latency: the follow-up call took 1.4 s (3B) and 2.6 s (7B) p50. The three-round variants ran
  after the two-round ones with the same model and the same first prompt, so Ollama's prompt
  cache may have shortened their follow-up calls (1.2 and 2.3 s p50).

Development (2026-12-05): round count and prompt were chosen on 120 other dev questions (seed 7,
none in the evaluation sample) over the whole corpus, retrieval only. Single-step complete@10 was
0.233 (2-hop 0.338, 3-hop 0.146, 4-hop 0). With the current prompt the 3B model reached 0.250
with two rounds (+2/−0), 0.267 with three (+4/−0) and 0.250 with four (+4/−2); the 7B model
replied `NONE` for 88–97% of the questions and reached 0.250 with any round count. A prompt that
names "a chain of two or more facts" gave the 3B model 0.267 with three or four rounds (four:
+6/−2, and 3-hop fell from 0.146 to 0.122) and the 7B model 0.242–0.250, so the prompt was not
changed. The evaluation ran two and three rounds; the gain of a third round on the slice (two
questions) did not carry over. Multi-step retrieval stays off by default.

## 2026-12-06 — Graph expansion (`20261206T120229Z_musique-graph`, `20261206T140805Z_hotpotqa-graph`, `20261206T153424Z_scifact-graph-check`, `20261206T154824Z_nfcorpus-graph-check`)

Configs: `benchmarks/configurations/multihop/musique-graph.toml` and `hotpotqa-graph.toml`. Same
samples, index and retrieval settings as the multi-step reports (500 questions each, seed 13,
bge-small-en-v1.5, hybrid, top_k 10, document-level ranking). Graph expansion with the defaults
chosen on the development slice: `seed_k` 3, `expand_k` 2, `max_entity_chunks` 50,
`co_mention_weight` 0.25, `query_weight` 1.0. On MuSiQue, qwen2.5:7b answered with single-step
retrieval and with graph expansion; a third variant ran graph expansion on top of multi-step
retrieval (two rounds, the 7B model writing the follow-up), retrieval only. HotpotQA ran
retrieval only. Run from a worktree at `66b062a`; MuSiQue took 2 h 06 min (20 min indexing),
HotpotQA 1 h 24 min (80 min indexing).

**MuSiQue**

| Variant | complete@10 | 2-hop | 3-hop | 4-hop | complete@5 | Recall@10 | MRR@10 | Contains answer | Retrieval p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| single-7b | 0.228 | 0.341 | 0.143 | 0.000 | 0.150 | 0.585 | 0.768 | 0.162 | 58 / 64 ms |
| graph-7b | 0.286 | 0.441 | 0.149 | 0.013 | 0.214 | 0.613 | 0.752 | 0.188 | 62 / 67 ms |
| graph-multi2-7b | 0.304 | 0.463 | 0.169 | 0.013 | 0.220 | 0.625 | 0.755 | - | 2.0 / 2.9 s |
| multi2-7b (earlier report) | 0.246 | 0.367 | 0.156 | 0.000 | 0.162 | 0.595 | 0.772 | 0.166 | 2.2 / 3.1 s |

The single-step variant reproduces the multi-step report exactly (every per-query complete@10 and
contains-answer score is identical), so the earlier multi-step variants compare on the same
questions.

| Difference [95% CI], p | graph-7b − single | graph-multi2-7b − single | graph-7b − multi2-7b | graph-multi2-7b − multi2-7b |
|---|---:|---:|---:|---:|
| complete@10 | +0.058 [+0.032, +0.084], <0.001 | +0.076 [+0.048, +0.104], <0.001 | +0.040 [+0.012, +0.068], 0.009 | +0.058 [+0.034, +0.084], <0.001 |
| complete@5 | +0.064 [+0.036, +0.092], <0.001 | +0.070 [+0.040, +0.100], <0.001 | | |
| Recall@10 | +0.027 [+0.014, +0.042], <0.001 | +0.040 [+0.025, +0.055], <0.001 | | |
| MRR@10 | −0.017 [−0.024, −0.009], <0.001 | | | |
| Contains answer | +0.026 [+0.000, +0.052], 0.064 | | | |

- Graph expansion completed 38 more questions and lost 9 (2-hop: +31/−4, 3-hop: +6/−5, 4-hop:
  +1/−0), three times the net gain of a follow-up query with the 7B model (+9/−0), at 4.5 ms instead
  of 2.2 s per question. The gains are bridge questions whose second paragraph is about an entity
  the first one names: "In which borough was Callum McManaman born?", "What award did the author of
  The Red Tree receive?", "Who is part of the band that performed Full Cooperation?".
- All 9 losses are the same mechanism: the two placed neighbours take ranks 2 and 4, so the original
  hits at ranks 9 and 10 fall out of the top 10, and in each lost question one of them was a
  supporting paragraph. The same shift lowers MRR@10 and Hit@2 (0.776 → 0.716): the second original
  hit moves to rank 3.
- Graph expansion and multi-step retrieval add up: on the merged rounds graph expansion reaches
  0.304, 9 questions more than on single-step retrieval, and the 3-hop rate rises from 0.143 to
  0.169. One 4-hop question is complete (none before). Recall@10 on 4-hop questions stays near 0.40:
  two placed neighbours cannot cover two missing paragraphs per question.
- Answers contain the reference 2.6 points more often (p = 0.064) and unsupported answers fall from
  8.6% to 7.0%. Answer scores stay low for the same reasons as in the multi-step report.
- Cost: the graph of the 21,523 chunks was built once, in 4.7 s, on the first graph query (about 22
  s per 100k chunks); it holds 109,400 entity keys and 229,646 links in about 31 MiB (peak 47 MiB
  while building, measured with `tracemalloc` on the corpus). Per query the median seed set reaches
  13 usable entities and 112 neighbour chunks; the graph stage adds 4.5 ms p50.

**HotpotQA**

| Variant | complete@10 | bridge | comparison | complete@5 | Recall@10 | MRR@10 | Retrieval p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| single | 0.780 | 0.723 | 0.991 | 0.654 | 0.886 | 0.925 | 175 / 197 ms |
| graph | 0.852 | 0.812 | 1.000 | 0.736 | 0.922 | 0.916 | 180 / 189 ms |
| multi-7b (earlier report) | 0.796 | | | 0.698 | 0.894 | 0.926 | 3.2 / 4.5 s |

| Difference [95% CI], p | graph − single | graph − multi-7b | graph − multi-3b |
|---|---:|---:|---:|
| complete@10 | +0.072 [+0.048, +0.098], <0.001 | +0.056 [+0.032, +0.082], <0.001 | +0.058 [+0.032, +0.084], <0.001 |
| complete@5 | +0.082 [+0.044, +0.118], <0.001 | | |
| Recall@10 | +0.036 [+0.024, +0.049], <0.001 | | |
| MRR@10 | −0.010 [−0.014, −0.005], <0.001 | | |
| nDCG@10 | −0.006 [−0.017, +0.006], 0.33 | | |

The single variant again reproduces the multi-step report's single-step retrieval exactly.

- Out of sample (the settings come from MuSiQue), graph expansion completed 40 questions and lost 4,
  all bridge questions but one: "When was the palace founded at which Columba de Dunbar died in
  1435?", "What year was the namesake of a small island in the Town of East Hampton born?". Bridge
  complete@10 rose from 0.723 to 0.812; a follow-up query from the 7B model had reached 0.796
  overall. The 4 losses are again a supporting paragraph at rank 9 or 10 pushed out.
- Comparison questions name both entities and were already complete at 10; at 5 they lost: 0.925 →
  0.802 (13 questions), because the second paragraph, often at rank 2 or 3, moves down to 3 or 5–6
  when two neighbours are placed at ranks 2 and 4. Over all questions complete@5 still rose (67
  gained, 26 lost).
- Cost: the graph of the 68,257 chunks took 26.1 s to build on the first query (38 s per 100k chunks
  against MuSiQue's 22 s: build time grows faster than the chunk count), and holds 341,895 entity
  keys and 933,764 links in about 101 MiB (peak 145 MiB). Per query: 12 usable entities and 107
  neighbours (medians); the stage adds 5 ms p50.

**Single-hop check (SciFact, NFCorpus)**

Both multi-hop sets passed the decision rule (complete@10 up with p < 0.001, no hop count or
question type down, build under a minute per 100k chunks). The rule only looked at multi-hop
questions, though, and a default applies to every collection, so before changing it the two
smallest BEIR sets of the retrieval-v1 suite ran with hybrid retrieval with and without graph
expansion (`benchmarks/configurations/graph/`; same index settings as the suite, whose hybrid
nDCG@10 the base variants reproduce: 0.712 and 0.359).

| Dataset | Queries | nDCG@10 | Graph − hybrid [95% CI], p | Recall@10 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| SciFact | 300 | 0.712 → 0.705 | −0.007 [−0.016, +0.002], 0.11 | 0.845 → 0.852 (p = 0.63) | 0.675 → 0.666 (p = 0.040) |
| NFCorpus | 323 | 0.359 → 0.348 | −0.011 [−0.016, −0.005], <0.001 | 0.173 → 0.171 (p = 0.41) | 0.569 → 0.564 (p = 0.17) |

Where one passage answers the question, the linked chunks placed at ranks 2 and 4 rarely help
and push down hits that were already right. The graph stage added under 1 ms there.

**Decision.** Graph expansion stays off by default: it raises multi-hop retrieval far more than
multi-step retrieval does, but it costs one to two points of MRR@10 everywhere and a point of
nDCG@10 on single-hop questions, and the rebuild after each write runs on the next query (26 s for
68k chunks). It is recommended, and documented, for collections whose questions chain facts
across documents with useful titles. A placement that keeps the first hits in place, and an
incremental graph, are the next steps before reconsidering the default.

Development (2026-12-06): settings were chosen on the MuSiQue development slice used for
multi-step tuning (120 dev questions, seed 7, none in the evaluation sample), retrieval only, over
the grid `seed_k` 3/5/10, `expand_k` 2/3/5, `co_mention_weight` 0/0.25/0.5 and `query_weight`
0/1, plus `max_entity_chunks` 20 and 200 for one setting. Single-step complete@10 was 0.233; every
one of the 54 graph settings scored between 0.275 and 0.342, and the marginal means differed by
less than a point per parameter (`seed_k` 3: 0.311, 5: 0.308, 10: 0.306; `expand_k` 2: 0.311, 3:
0.309, 5: 0.304). With a surface this flat the best cell (0.342) is noise, so the defaults take
the best marginals, `seed_k` 3 and `expand_k` 2, and keep `co_mention_weight` 0.25 and
`query_weight` 1.0, which cost nothing measurable here and should matter on corpora whose titles
are less useful (0.308 complete@10 and 0.217 complete@5 on the slice, the second-best
complete@5). `max_entity_chunks` 20 lowered complete@10 by one question and 200 changed nothing,
so it stays 50. Before tuning, an offline check counted the supporting-paragraph pairs the graph
can link at all: 18.6% of MuSiQue's pairs share a title-mention link (32.4% on 2-hop questions,
and 55.7% more only a co-mention), against 62.1% on HotpotQA.

## 2026-12-06 — Graph expansion placement (`20261206T181754Z_musique-placement`, `20261206T184531Z_hotpotqa-placement`, `20261206T180222Z_scifact-placement`, `20261206T175217Z_nfcorpus-placement`)

Configs: `benchmarks/configurations/graph/*-placement.toml`. Question: the first graph expansion
placed two linked chunks at ranks 2 and 4 and lost MRR everywhere and nDCG@10 on single-hop
questions; does a placement that leaves the first hits alone keep the multi-hop gain? Two new
settings: `first_rank` (rank of the first placed chunk; the hits above it keep their ranks) and
`min_query_ratio` (place a linked chunk only if its BM25 score reaches that fraction of the top
hit's). Same samples and index settings as the graph reports, retrieval only (so each query
retrieves 30 chunks; the answered MuSiQue variants of the graph report retrieved 10, and graph
expansion with today's placement differs from that report on one question). Each run compares
hybrid retrieval without graph expansion, today's placement (`expand_k` 2, `first_rank` 2) and
the placement chosen on development data (`expand_k` 1, `first_rank` 6, no ratio). Run from a
worktree at `1a8055f`; 2 h 15 min, 2 h 6 min of it indexing.

| Dataset | Metric | No graph | Ranks 2 and 4 | **Rank 6** | Rank 6 − no graph [95% CI], p |
|---|---|---:|---:|---:|---:|
| MuSiQue | complete@10 | 0.228 | 0.288 | **0.268** | +0.040 [+0.020, +0.062], <0.001 |
| | 2-hop / 3-hop / 4-hop | 0.341 / 0.143 / 0.000 | 0.441 / 0.156 / 0.013 | 0.411 / 0.143 / 0.013 | |
| | complete@5 | 0.150 | 0.214 | 0.148 | −0.002 [−0.006, 0.000], 1.0 |
| | MRR@10 | 0.768 | 0.752 | 0.769 | +0.000 [−0.001, +0.002], 0.57 |
| | nDCG@10 | 0.557 | 0.565 | 0.567 | +0.010 [+0.005, +0.015], <0.001 |
| HotpotQA | complete@10 | 0.780 | 0.852 | **0.834** | +0.054 [+0.032, +0.076], <0.001 |
| | bridge / comparison | 0.723 / 0.991 | 0.812 / 1.000 | 0.792 / 0.991 | |
| | complete@5 | 0.654 | 0.736 | 0.656 | +0.002 [0.000, +0.006], 1.0 |
| | MRR@10 | 0.925 | 0.916 | 0.925 | +0.000 [−0.000, +0.000], 1.0 |
| | nDCG@10 | 0.829 | 0.823 | 0.841 | +0.013 [+0.008, +0.018], <0.001 |
| SciFact | nDCG@10 | 0.712 | 0.705 | **0.712** | −0.000 [−0.001, +0.000], 0.49 |
| | MRR@10 | 0.675 | 0.666 | 0.675 | −0.000 [−0.001, +0.000], 0.49 |
| NFCorpus | nDCG@10 | 0.359 | 0.348 | **0.358** | −0.000 [−0.002, +0.002], 0.68 |
| | MRR@10 | 0.569 | 0.564 | 0.569 | +0.000 [−0.001, +0.002], 0.85 |

The no-graph variants reproduce the earlier reports (HotpotQA and both BEIR sets exactly; MuSiQue
complete@10 exactly), and on HotpotQA today's placement does too.

- One linked chunk at rank 6 keeps two thirds of the multi-hop gain (MuSiQue +25/−5 questions
  against +38/−8; HotpotQA +30/−3 against +40/−4) and none of the cost: MRR@10 is unchanged on
  all four sets, and nDCG@10 rises on both multi-hop sets and does not move on the single-hop
  ones (−0.04 and −0.02 points, p > 0.4). Retrieval latency rises by 1–12 ms p50.
- The price is complete@5: the linked chunk sits at rank 6, so it completes questions only within
  the top 10. With `top_k` 5 (the engine's default) the placed chunk takes rank 5 instead, which
  was not measured.
- Every loss on both sets is a supporting paragraph at rank 10 pushed out by the placed chunk.
- 3-hop questions on MuSiQue stay at 0.143 (+4/−4); the gains are 2-hop (+20/−1) and bridge
  questions. Comparison questions on HotpotQA keep their complete@5 (0.925), which today's
  placement had cut to 0.802.
- Decision rule (spec `2026-12-06-graph-placement-design.md`): complete@10 up on MuSiQue and
  HotpotQA with p < 0.001, no hop count or question type down, nDCG@10 and MRR@10 on SciFact and
  NFCorpus down by at most 0.04 points and not significantly. It passes, so the defaults become
  `expand_k` 1 and `first_rank` 6 (`min_query_ratio` 0). Graph expansion now qualifies to be on by
  default; the switch waits for the graph to stop blocking the first query after a write.

Development (2026-12-06): a grid of `first_rank` 2/3/4/6, `min_query_ratio` 0/0.25/0.5/1 and
`expand_k` 1/2 on the MuSiQue development slice (120 dev questions, seed 7; complete@10) and
NFCorpus dev (324 questions; nDCG@10 against hybrid without graph expansion, 0.323). The rule
took the best MuSiQue complete@10 among the settings that lowered NFCorpus dev nDCG@10 by at most
0.2 points.

| Setting | MuSiQue complete@10 | MuSiQue MRR@10 | NFCorpus dev nDCG@10 change |
|---|---:|---:|---:|
| no graph | 0.233 | 0.702 | – |
| `expand_k` 2, `first_rank` 2 (before) | 0.308 | 0.692 | −0.94 |
| `expand_k` 2, `first_rank` 6 | 0.308 | 0.702 | −0.32 |
| `expand_k` 1, `first_rank` 4 | 0.292 | 0.701 | −0.24 |
| **`expand_k` 1, `first_rank` 6** | **0.292** | **0.702** | **−0.13** |
| `expand_k` 1, `first_rank` 6, ratio 0.25 | 0.275 | 0.702 | −0.09 |
| any setting with ratio 1 | 0.233 | 0.695–0.702 | −0.08 to −0.01 |

A later `first_rank` cost no complete@10 at all with `expand_k` 2 and lowered the single-hop cost
by two thirds. The ratio threshold removed the multi-hop gain faster than the single-hop cost
(0.308 → 0.275 → 0.258 → 0.233 for ratios 0, 0.25, 0.5 and 1 with `expand_k` 2, `first_rank` 2):
the page a bridge question needs shares few words with the question, which is why it was missed.

## 2026-12-07 — Graph upkeep and graph expansion at `top_k` 5 (`20261207_graph-upkeep`, `20261207T100212Z_musique-default`, `20261207T102701Z_hotpotqa-default`, `20261207T122427Z_scifact-default`, `20261207T124458Z_nfcorpus-default`)

**Upkeep.** The entity graph is now updated in place by the engine's writes instead of being
rebuilt on the next graph query (`scripts/bench_graph.py`, hashing embeddings, sparse retrieval,
`top_k` 10). Over 200 one-document writes, a quarter of them deletions, each followed by a graph
query, there was no rebuild on MuSiQue (21,523 chunks) or HotpotQA (68,257); the graph stage took
2.9 and 5.1 ms p50 after a write, where every such query used to wait 5.8 and 25.3 s. All 300
check queries per set returned the same hits and scores as a graph built from scratch. A write by
another process is served from the previous graph (marked `stale`, 156 and 345 ms) while the
graph is rebuilt in the background. The graph keeps each chunk's name spans so that updates stay
exact, which doubles its memory (31 → 62 MiB on MuSiQue, 102 → 198 MiB on HotpotQA).

**Graph expansion at `top_k` 5.** The placement runs measured the placed chunk at rank 6 with 30
hits; at the engine's default `top_k` of 5 it takes rank 5. Each variant returned exactly five
hits (`evidence_returned`), hybrid retrieval with bge-small-en-v1.5, the same samples as before.
The decision rule was fixed before the runs (design spec 2026-12-07): on by default if complete@5
rises on MuSiQue and HotpotQA with p < 0.05, no hop count or question type loses more than a
point, and nDCG@5 and Recall@5 on SciFact and NFCorpus fall by at most 0.3 points with no
significant drop.

| Set (queries) | Metric | No graph | Graph | Difference [95% interval] | p |
|---|---|---:|---:|---|---:|
| MuSiQue (500) | complete@5 | 0.148 | 0.190 | +0.042 [+0.020, +0.064] | <0.001 |
| HotpotQA (500) | complete@5 | 0.654 | 0.752 | +0.098 [+0.068, +0.128] | <0.001 |
| SciFact (300) | nDCG@5 | 0.6773 | 0.6786 | +0.0012 [−0.0045, +0.0072] | 0.722 |
| SciFact (300) | Recall@5 | 0.7493 | 0.7542 | +0.0049 [−0.0084, +0.0193] | 0.582 |
| NFCorpus (323) | nDCG@5 | 0.3573 | 0.3507 | **−0.0067** [−0.0122, −0.0014] | **0.019** |
| NFCorpus (323) | Recall@5 | 0.1243 | 0.1240 | −0.0003 [−0.0048, +0.0039] | 0.909 |

By question type, complete@5 rose by 7.8 points on MuSiQue 2-hop questions and was unchanged on
3- and 4-hop ones (0.039 and 0); on HotpotQA it rose by 12.9 points on bridge questions and fell
by **1.9 points on comparison questions** (0.925 → 0.906, 2 of 106). On NFCorpus 29 queries lost
nDCG@5 and 14 gained: its queries have many graded relevant documents, and the chunk placed at
rank 5 often displaces one of them. Two conditions failed (NFCorpus nDCG@5 and HotpotQA
comparison questions), so **graph expansion stays off by default**. The graph stage took 1.8 to
4.4 ms p50.

## 2026-12-09 — Graph expansion gate (development only)

At `top_k` 5 the expander always placed its best neighbour; on NFCorpus that was almost always a
chunk linked only by co-mentions (both chunks mention "Vitamin D"), since its titles are article
titles, not entity names. Multi-hop bridges are the other kind of link: one chunk mentions what
the other is about. The gate `min_about_link` keeps only neighbours whose *about links* (weight 1)
reach a threshold and places the best remaining one, or nothing. The candidates, the selection
rule and the decision rule were fixed before the multi-hop development data was read (design
spec 2026-12-07).

**Development** (outside the evaluation samples, retrieval only, `top_k` 5, graph defaults,
hybrid, bge-small-en-v1.5; a scratch probe computed every gate from the same graph lookups, and
its ungated variant reproduced the engine's graph expansion exactly). Differences against no
graph expansion, in points, with the number of queries that gained/lost:

| Gate | NFCorpus dev nDCG@5 (324) | SciFact train nDCG@5 (809) | MuSiQue dev complete@5 (1,917) | HotpotQA dev complete@5 (1,000) | HotpotQA comparison (192) |
|---|---:|---:|---:|---:|---:|
| none (graph) | −1.29 (10/38) | −0.37 (7/15) | +4.96 (119/24) | +8.30 (108/25) | −3.12 (1/7) |
| about > 0 | −0.51 (1/12) | −0.05 (0/1) | +6.26 (142/22) | +10.00 (124/24) | −3.65 (1/8) |
| about ≥ 4 | −0.20 (1/5) | 0.00 (0/0) | +6.42 (142/19) | +10.30 (127/24) | −3.12 (2/8) |
| about ≥ 6 | −0.18 (0/4) | 0.00 (0/0) | +6.89 (149/17) | +10.50 (127/22) | −3.12 (2/8) |
| about ≥ 8 | 0.00 (0/0) | 0.00 (0/0) | +6.00 (128/13) | +10.00 (122/22) | −3.12 (2/8) |
| about share ≥ 0.75 | −0.46 (1/11) | −0.05 (0/1) | +6.00 (144/29) | +12.00 (143/23) | −3.12 (2/8) |
| link ≥ 8 (no split) | −0.20 (1/5) | −0.07 (0/2) | +5.43 (118/14) | +8.40 (105/21) | −3.12 (1/7) |

The gate does what it was meant to on the single-hop sets: with `about ≥ 8` no NFCorpus or
SciFact query changes, and every about-link gate raises complete@5 on both multi-hop sets more
than no gate does, because dropping co-mention neighbours lets a better bridge take rank 5
(MuSiQue +6.9 points with `about ≥ 6` against +5.0; HotpotQA bridge questions +13.7 against
+11.0).

**No gate qualifies.** The rule also required HotpotQA comparison questions to lose at most 0.5
points, and every candidate, gated or not, loses 3.1 to 3.7 (6 or 7 of 192 questions, net). A
comparison question needs one paragraph about each of its two entities; the gate does not stop
the placed chunk from pushing the second one out of the top 5, since that chunk is a real about
link. As the rule says, nothing changes by default and the evaluation runs were not made:
`min_about_link` lands as an opt-in setting (default 0). For multi-hop collections, 6 to 8 gave
the best development trade-off.

## 2026-12-09 — Keeping the pages the question names (`20261209T132240Z_musique-protect`, `20261209T135003Z_hotpotqa-protect`, `20261209T152239Z_scifact-protect`, `20261209T153707Z_nfcorpus-protect`)

In all seven HotpotQA development comparison questions that graph expansion made incomplete
(eight with `min_about_link` 8), the page about the second entity the question names was at
rank 5, and the placed chunk, linked to the first entity, pushed it out. `protect_named` keeps a
hit whose document title the question names as a whole phrase (normalized like entity keys):
from `first_rank` on, the lowest unnamed hit gives way to the placed chunk, and if every hit
there is named, nothing is placed. The variants, the selection rule and the decision rule were
fixed before the development data was read (design spec 2026-12-09).

**Development** (the same data and scratch probe as the gate, which reproduced the engine's
graph expansion with and without protection exactly). Differences against no graph expansion,
in points, with queries gained/lost:

| Variant | NFCorpus dev nDCG@5 (324) | SciFact train nDCG@5 (809) | MuSiQue dev complete@5 (1,917) | HotpotQA dev complete@5 (1,000) | HotpotQA comparison (192) |
|---|---:|---:|---:|---:|---:|
| graph | −1.29 (10/38) | −0.37 (7/15) | +4.96 (119/24) | +8.30 (108/25) | −3.12 (1/7) |
| protect | −1.29 | −0.37 | +5.06 (118/21) | +9.20 | +0.52 (1/0) |
| protect + about ≥ 4 | −0.20 | 0.00 | +6.42 (139/16) | +11.00 | +0.52 |
| protect + about ≥ 6 | −0.18 (0/4) | 0.00 | +6.83 (146/15) | +11.20 | +0.52 |
| protect + about ≥ 8 | 0.00 (0/0) | 0.00 | +6.05 (127/11) | +10.70 (120/13) | +0.52 (2/1) |

Protection turns the comparison loss into a small gain for every variant and leaves bridge
questions almost as they were (+11.26 points against +11.01 without it, +13.12 with the gate
either way).
The selection rule allowed at most 0.1 points of nDCG@5 loss on NFCorpus and SciFact, which only
`min_about_link` 8 meets, so it was chosen (sum of multi-hop gains 16.75 points).

**Evaluation** (`graph/*-protect.toml`: the samples of 2026-12-07, hybrid, bge-small-en-v1.5,
`top_k` 5, five hits returned; the `graph` variant reproduces the 2026-12-07 graph variant query
by query). Intervals: paired bootstrap; p: paired randomization test (`glassrag benchmark
compare`), not adjusted for multiple comparisons.

| Set (queries) | Metric | No graph | Graph | Protected | Protected − no graph [95% interval] | p |
|---|---|---:|---:|---:|---|---:|
| MuSiQue (500) | complete@5 | 0.148 | 0.190 | 0.196 | +0.048 [+0.028, +0.070] | <0.001 |
| HotpotQA (500) | complete@5 | 0.654 | 0.752 | 0.778 | +0.124 [+0.094, +0.154] | <0.001 |
| SciFact (300) | nDCG@5 | 0.6773 | 0.6786 | 0.6773 | 0 (identical) | 1.000 |
| SciFact (300) | Recall@5 | 0.7493 | 0.7542 | 0.7493 | 0 (identical) | 1.000 |
| NFCorpus (323) | nDCG@5 | 0.3573 | 0.3507 | 0.3576 | +0.0003 [+0.0000, +0.0008] | 1.000 |
| NFCorpus (323) | Recall@5 | 0.1243 | 0.1240 | 0.1244 | +0.0001 [+0.0000, +0.0002] | 1.000 |

By question type (complete@5, no graph → protected, gained/lost): MuSiQue 2-hop 0.252 → 0.337
(+8.5 points, 25/2), 3-hop 0.039 → 0.045 (1/0), 4-hop unchanged at 0; HotpotQA bridge 0.581 →
0.736 (+15.5, 63/2), comparison 0.925 → 0.934 (+0.9, 1/0), where ungated graph expansion lost
1.9 points (1/3). On NFCorpus one query gained and none lost (29 lost with ungated graph
expansion); on SciFact no query changed. The graph stage took 0.9 to 5.0 ms p50.

Every condition of the decision rule holds, so **graph expansion is on by default** with
`protect_named` and `min_about_link` 8. A caveat: these evaluation samples also decided the
2026-12-07 attempt and fixed the targets of the gate and of this change (their losses were
read from the development sets, but the conditions they had to meet came from the test
results), so this is a third look at the same test data. The development gains were of the
same size, and a fresh sample of HotpotQA or MuSiQue questions is the cleaner check.

## 2026-12-10 — Graph expansion on fresh HotpotQA questions (`20261209T185207Z_hotpotqa-fresh`)

The 0.9.0 default (graph expansion with `protect_named` and `min_about_link` 8) was decided on
evaluation samples that had decided the earlier attempts too. To check it on unseen data,
`scripts/hotpotqa_fresh_split.py` writes the HotpotQA dev questions outside the evaluation
sample (500, seed 13) and the probes' development sample (1,000, seed 7) as the split `fresh`:
5,905 questions, none of them in the probe output or the evaluation report. `graph/hotpotqa-fresh.toml`
draws 1,000 of them (seed 13: 810 bridge, 190 comparison) and runs them as
`graph/hotpotqa-protect.toml` does (hybrid, bge-small-en-v1.5, `top_k` 5, five hits returned).
The rule was fixed before the run (design spec 2026-12-09, graph-fresh): confirmed if complete@5
rises with p < 0.05 and neither question type loses more than a point; otherwise the default goes
back to off. MuSiQue has no unused dev questions and is not part of this check. The runner warns
that the dataset differs from the catalog fingerprint, because the split file is new.

| Metric | No graph | Default | Difference [95% interval] | p |
|---|---:|---:|---|---:|
| complete@5 | 0.627 | 0.748 | +0.121 [+0.100, +0.142] | <0.001 |
| nDCG@5 | 0.7834 | 0.8134 | +0.0300 [+0.0249, +0.0352] | <0.001 |
| Recall@5 | 0.8020 | 0.8650 | +0.0630 [+0.0525, +0.0740] | <0.001 |

Bridge questions rose from 0.553 to 0.701 (+14.8 points, 125 gained, 5 lost) and comparison
questions from 0.942 to 0.947 (+0.5, 1 gained, none lost). MRR@5 and Hit@2 were unchanged (0.909
→ 0.910, 0.933). The graph stage took 4.8 ms p50. **The default is confirmed**, with a gain of
the same size as on the evaluation sample (+12.4 points there).

## 2027-01-01 — Full rerun of the fresh HotpotQA benchmark under 0.10.0 (`20261231T211058Z_hotpotqa-fresh`)

The retrieval rankings in the preprint come from the 0.9.0 report of 2026-12-10. To check that they
hold for the release the preprint points to, `graph/hotpotqa-fresh.toml` was run again from a clean
checkout of the `v0.10.0` tag (f177d5a), with a new index over all 66,635 paragraphs. Machine,
dataset fingerprint, embedding model revision, Python and library versions are those of the first
run; the recorded settings differ only in paths and in names changed by the move to glassrag.

**All 1,000 rankings are identical in both variants**, in documents and in order, and so is every
per-query metric: complete@5 is again 0.627 without the graph and 0.748 with it (126 questions
gained, 5 lost). `scripts/analyze_hotpotqa_preprint.py` gives the same tables on both reports,
latencies aside. To repeat the comparison:

```bash
uv run glassrag benchmark compare benchmarks/reports/20261209T185207Z_hotpotqa-fresh \
  benchmarks/reports/20261231T211058Z_hotpotqa-fresh --metric complete@5
```

| Time | 0.9.0 | 0.10.0 |
|---|---:|---:|
| Retrieval without graph, p50 / p95 | 181.2 / 217.0 ms | 154.8 / 160.4 ms |
| Retrieval with graph, p50 / p95 | 182.5 / 214.2 ms | 162.2 / 170.0 ms |
| Graph stage, p50 / p95 | 4.8 / 7.6 ms | 4.6 / 7.3 ms |
| Graph build, on the first query | 30.3 s | 25.5 s |
| Indexing | 5,198 s | 4,707 s |

These are single runs with the load on the machine not controlled, so the lower times are not
evidence that 0.10.0 is faster. The gap between the two retrieval medians moved from 1.3 to 7.3 ms
while the graph stage itself did not change much, so the stage time is the better measure of what
graph expansion costs.

## 2027-01-01 — Graph expansion on 2WikiMultihopQA (`20270101T070832Z_2wikimultihopqa`)

The default had been confirmed on unused questions, but of a dataset its settings were partly chosen
on. 2WikiMultihopQA had not been used in this project, so it tests whether the gain carries over with
nothing changed. The rule and the source were fixed before the download (design spec 2027-01-01,
graph-2wiki): confirmed if complete@5 rises with p < 0.05 and none of the four question types loses
more than a point. The corpus pools the context paragraphs of all 12,576 dev questions (54,957
paragraphs). `graph/2wikimultihopqa.toml` draws 1,000 questions (seed 13) and otherwise equals
`graph/hotpotqa-fresh.toml`; the other 11,576 stay unused.

| Metric | No graph | Default | Difference [95% interval] | p |
|---|---:|---:|---|---:|
| complete@5 | 0.373 | 0.540 | +0.167 [+0.143, +0.191] | <0.001 |
| nDCG@5 | 0.7426 | 0.7976 | +0.0550 [+0.0489, +0.0611] | <0.001 |
| Recall@5 | 0.6913 | 0.7990 | +0.1078 [+0.0955, +0.1200] | <0.001 |

MRR@5 (0.978), Hit@2 (0.993) and complete@2 (0.257) did not change on any question. By type
(`scripts/multihop_analysis.py REPORT --metric complete@5 --pair single:default`):

| Type | Questions | No graph | Default | Points [95% interval] | p | Gained | Lost |
|---|---:|---:|---:|---|---:|---:|---:|
| compositional | 389 | 0.231 | 0.571 | +33.9 [+29.0, +38.8] | <0.001 | 136 | 4 |
| inference | 136 | 0.294 | 0.522 | +22.8 [+15.4, +30.1] | <0.001 | 33 | 2 |
| comparison | 253 | 0.960 | 0.960 | 0 | 1.000 | 0 | 0 |
| bridge_comparison | 222 | 0.000 | 0.018 | +1.8 [+0.5, +3.6] | 0.122 | 4 | 0 |

**The default is confirmed on a second dataset.** The gain is where the spec expected it: in
questions whose second paragraph is about an entity the first one names. Comparison questions name
both pages, which hybrid retrieval already finds. Bridge-comparison questions need four paragraphs
in five hits and the graph places one: it took 100 of the 222 from two of the four to three, but only
4 to all four, and the change in complete@5 is not significant. The six losses had their last
supporting paragraph at rank 4 or 5.

Limits. 2WikiMultihopQA generates its questions from templates over Wikidata relations between the
entities of Wikipedia pages, and graph expansion follows links between titles and the entities a text
names, so the dataset suits the method; the size of the gain should not be expected on other kinds of
documents. At 0.540, almost half of the questions still miss a paragraph in the top 5.

Latency is not comparable between the variants here: the load on the machine was not controlled, and
the variant that does more work came out faster (p50 152.6 ms with the graph, 179.2 ms without). The
graph stage took 4.6 ms p50, as on HotpotQA, and building the graph 27.4 s. Indexing took 5,060 s.

## Next experiments

1. Persist the BM25 arrays across restarts if start-up rebuilds matter for large collections.
2. Measure structure chunking on the short BEIR documents before making it the default.
3. Measure multilingual-e5-base or BGE-M3 on MIRACL, and a multilingual reranker, now that
   e5-small has closed the gap with BM25.
4. Measure the answerability check with larger or thinking models (with enough token budget),
   and on a second dataset with unanswerable questions; the prompt changes tried so far only
   moved along the abstention trade-off.
5. Measure the entailment check on answers generated by the engine (cited sentences labelled as
   supported or not), and on sentences that need two sources together.
6. Measure the per-document cap on questions whose evidence spans several documents
   (multi-document QA), where source diversity should matter.
7. Measure multi-step retrieval with a follow-up placement that keeps the first round's top
   hits (for example after rank 5). On MuSiQue one round never completes a 4-hop question and
   follow-ups rarely help: try upfront question decomposition, a deeper candidate pool per round
   (top_k above 10 for questions with four paragraphs) or a stronger model for the follow-up
   queries.
8. Graph expansion: measure it on multi-hop questions over documents that are not Wikipedia pages,
   since MuSiQue, HotpotQA and 2WikiMultihopQA all are; more than one placed chunk for questions
   that need four paragraphs; LLM entity extraction against the rule-based extractor on the 3- and
   4-hop questions the graph still misses; a compact span index if the doubled graph memory matters.
