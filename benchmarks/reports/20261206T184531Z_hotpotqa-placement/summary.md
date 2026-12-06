# Benchmark: hotpotqa-placement

- Dataset: `hotpotqa` (dev), 66635 documents, 500 queries
- Started: 2026-12-06T18:45:31.762323+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| single | 0.829 | 0.820 | 0.886 | 0.925 | 0.948 | 156.9 | 164.4 |
| graph | 0.823 | 0.859 | 0.922 | 0.916 | 0.900 | 182.7 | 207.0 |
| graph-placed | 0.841 | 0.821 | 0.913 | 0.925 | 0.948 | 168.5 | 182.6 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
