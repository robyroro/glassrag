# Benchmark: smoke-generation

- Dataset: `smoke` (test), 17 documents, 30 queries
- Started: 2026-11-29T17:05:18.630574+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | Recall@5 | MRR@5 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| hybrid-rerank-qwen2.5-3b | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 372.1 | 490.3 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| hybrid-rerank-qwen2.5-3b | 0.444 | 0.177 | 1.000 | 0.037 | 1.000 | 0.000 | 464.6 |

Latency is wall-clock retrieval time per query (all stages), measured in-process.
See `manifest.json` for exact configuration, versions and model revisions.
