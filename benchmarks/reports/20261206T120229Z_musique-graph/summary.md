# Benchmark: musique-graph

- Dataset: `musique` (dev), 21100 documents, 500 queries
- Started: 2026-12-06T12:02:29.173355+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| single-7b | 0.557 | 0.493 | 0.585 | 0.768 | 0.776 | 57.6 | 64.4 |
| graph-7b | 0.564 | 0.525 | 0.613 | 0.752 | 0.716 | 62.1 | 66.9 |
| graph-multi2-7b | 0.571 | 0.531 | 0.625 | 0.755 | 0.718 | 2041.4 | 2949.3 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| single-7b | 0.162 | 0.040 | 1.000 | 0.086 | - | 0.538 | 1026.8 | 5052.4 |
| graph-7b | 0.188 | 0.045 | 1.000 | 0.070 | - | 0.542 | 1044.3 | 5196.3 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
