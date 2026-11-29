# Benchmark: smoke-generation

- Dataset: `smoke` (test), 17 documents, 30 queries
- Started: 2026-11-29T17:07:56.853751+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| hybrid-rerank-qwen2.5-3b | 1.000 | 1.000 | 1.000 | 1.000 | 387.7 | 486.9 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hybrid-rerank-qwen2.5-3b | 0.688 | 0.253 | 1.000 | 0.000 | 1.000 | 0.407 | 464.6 | 1753.7 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
