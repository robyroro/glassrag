# Benchmark: musique-multistep

- Dataset: `musique` (dev), 21100 documents, 500 queries
- Started: 2026-12-06T05:42:41.203349+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| single-3b | 0.557 | 0.493 | 0.585 | 0.768 | 0.776 | 68.0 | 74.2 |
| multi2-3b | 0.564 | 0.505 | 0.592 | 0.771 | 0.792 | 1407.1 | 2006.1 |
| multi3-3b | 0.564 | 0.505 | 0.591 | 0.772 | 0.792 | 1808.7 | 3330.8 |
| single-7b | 0.557 | 0.493 | 0.585 | 0.768 | 0.776 | 70.0 | 80.9 |
| multi2-7b | 0.565 | 0.503 | 0.595 | 0.772 | 0.788 | 2226.6 | 3140.5 |
| multi3-7b | 0.566 | 0.506 | 0.597 | 0.772 | 0.788 | 2250.4 | 4077.1 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| single-3b | 0.120 | 0.032 | 1.000 | 0.106 | - | 0.616 | 1026.8 | 3102.6 |
| multi2-3b | 0.144 | 0.036 | 0.994 | 0.110 | - | 0.602 | 1023.2 | 3485.1 |
| multi3-3b | 0.142 | 0.038 | 1.000 | 0.122 | - | 0.600 | 1023.6 | 3365.1 |
| single-7b | 0.162 | 0.040 | 1.000 | 0.086 | - | 0.538 | 1026.8 | 5465.9 |
| multi2-7b | 0.166 | 0.041 | 1.000 | 0.084 | - | 0.536 | 1024.9 | 5942.9 |
| multi3-7b | 0.166 | 0.041 | 1.000 | 0.086 | - | 0.534 | 1024.5 | 5779.4 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
