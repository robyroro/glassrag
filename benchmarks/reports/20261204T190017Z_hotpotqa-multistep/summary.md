# Benchmark: hotpotqa-multistep

- Dataset: `hotpotqa` (dev), 66635 documents, 500 queries
- Started: 2026-12-04T19:00:17.512193+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| single-3b | 0.829 | 0.820 | 0.886 | 0.925 | 0.948 | 169.0 | 190.7 |
| multi-3b | 0.828 | 0.828 | 0.893 | 0.923 | 0.936 | 1544.7 | 2149.0 |
| single-7b | 0.829 | 0.820 | 0.886 | 0.925 | 0.948 | 169.9 | 198.3 |
| multi-7b | 0.842 | 0.843 | 0.894 | 0.926 | 0.954 | 3224.3 | 4493.6 |

## Answers

| Variant | Contains answer | Token F1 | Citation validity | Unsupported | Correct abstention | False abstention | Mean context tokens | Generation p50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| single-3b | 0.456 | 0.115 | 0.988 | 0.106 | - | 0.204 | 1002.4 | 3225.6 |
| multi-3b | 0.456 | 0.117 | 1.000 | 0.118 | - | 0.204 | 994.5 | 3465.0 |
| single-7b | 0.540 | 0.136 | 1.000 | 0.054 | - | 0.134 | 1002.4 | 7487.8 |
| multi-7b | 0.560 | 0.137 | 1.000 | 0.044 | - | 0.132 | 1000.1 | 8104.8 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
