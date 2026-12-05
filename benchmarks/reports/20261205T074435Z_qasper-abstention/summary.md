# Benchmark: qasper-abstention

- Dataset: `qasper-qa` (test), 416 documents, 300 queries
- Started: 2026-12-05T07:44:35.088621+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| qwen2.5-3b@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 61.5 | 82.9 |
| qwen2.5-7b@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 68.1 | 81.7 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| qwen2.5-3b@document | 0.154 | 0.116 | 1.000 | 0.267 | 0.949 | 0.652 | 1466.3 | 537.8 |
| qwen2.5-7b@document | 0.462 | 0.246 | 0.976 | 0.004 | 0.747 | 0.154 | 1466.3 | 2341.8 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
