# Benchmark: musique-placement

- Dataset: `musique` (dev), 21100 documents, 500 queries
- Started: 2026-12-06T18:17:54.179459+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| single | 0.557 | 0.493 | 0.586 | 0.768 | 0.776 | 61.7 | 66.1 |
| graph | 0.565 | 0.525 | 0.615 | 0.752 | 0.716 | 63.0 | 67.8 |
| graph-placed | 0.567 | 0.493 | 0.608 | 0.769 | 0.776 | 63.0 | 68.0 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
