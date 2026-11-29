# Experiment log

Chronological record of evaluation runs. Each entry names the report directory under
`benchmarks/reports/`, which contains the manifest (configuration, versions, model revisions,
hardware, dataset fingerprint), aggregate results and per-query raw output.

All runs below used the bundled smoke corpus (17 documents, 27 judged queries, 3 unanswerable)
on one machine: AMD Ryzen 5 3600 (6 cores / 12 threads), 32 GB RAM, Windows 11, CPU only.
With n = 27, a difference of one query is 3.7 percentage points; none of the differences below
should be read as statistically meaningful.

Report manifests originally contained absolute local paths. They were rewritten to relative
paths with `rag_engine.evaluation.runner.portable_paths` before being committed; no measured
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

## Next experiments

1. Run a public BEIR dataset (SciFact is small enough for CPU) to obtain non-saturated retrieval
   numbers; requires downloading the dataset under its license.
2. Compare chunking strategies on a corpus with long, structured documents.
3. Evaluate a second generation model to separate model effects from prompt effects.
4. Replace or complement lexical support with an NLI-style entailment check and measure its
   precision on mis-citations.
