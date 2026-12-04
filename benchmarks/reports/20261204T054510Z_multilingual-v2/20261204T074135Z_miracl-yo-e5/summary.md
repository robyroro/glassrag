# Benchmark: miracl-yo-e5

- Dataset: `miracl-yo` (dev), 49043 documents, 119 queries
- Started: 2026-12-04T07:41:35.699516+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.505 | 0.622 | 0.674 | 0.473 | 0.336 | 58.4 | 63.3 |
| dense-potion | 0.286 | 0.354 | 0.389 | 0.259 | 0.185 | 81.8 | 86.5 |
| hybrid-potion | 0.422 | 0.521 | 0.641 | 0.371 | 0.227 | 82.6 | 89.4 |
| dense-e5 | 0.460 | 0.576 | 0.653 | 0.403 | 0.261 | 166.5 | 200.3 |
| hybrid-e5 | 0.633 | 0.762 | 0.824 | 0.590 | 0.429 | 157.3 | 184.5 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
