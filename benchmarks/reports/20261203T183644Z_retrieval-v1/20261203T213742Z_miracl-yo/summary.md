# Benchmark: miracl-yo

- Dataset: `miracl-yo` (dev), 49043 documents, 119 queries
- Started: 2026-12-03T21:37:42.107721+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.505 | 0.622 | 0.674 | 0.473 | 0.336 | 48.5 | 57.0 |
| dense | 0.286 | 0.354 | 0.389 | 0.260 | 0.185 | 69.8 | 80.6 |
| hybrid | 0.422 | 0.521 | 0.641 | 0.371 | 0.227 | 70.9 | 79.6 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
