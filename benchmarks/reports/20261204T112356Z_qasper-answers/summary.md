# Benchmark: qasper-answers

- Dataset: `qasper-qa` (test), 416 documents, 300 queries
- Started: 2026-12-04T11:23:56.849072+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| qwen2.5-3b@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 68.5 | 92.8 |
| qwen2.5-7b@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 67.3 | 87.3 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| qwen2.5-3b@document | 0.403 | 0.252 | 0.962 | 0.652 | 0.519 | 0.118 | 1466.3 | 5129.0 |
| qwen2.5-7b@document | 0.480 | 0.262 | 0.978 | 0.009 | 0.595 | 0.095 | 1466.3 | 12963.0 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
