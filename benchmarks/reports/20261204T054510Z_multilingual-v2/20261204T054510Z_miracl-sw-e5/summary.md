# Benchmark: miracl-sw-e5

- Dataset: `miracl-sw` (dev), 131924 documents, 482 queries
- Started: 2026-12-04T05:45:10.828007+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.422 | 0.454 | 0.555 | 0.430 | 0.315 | 196.4 | 219.1 |
| dense-potion | 0.201 | 0.200 | 0.280 | 0.216 | 0.151 | 265.1 | 309.8 |
| hybrid-potion | 0.368 | 0.389 | 0.520 | 0.375 | 0.268 | 264.1 | 292.8 |
| dense-e5 | 0.681 | 0.704 | 0.784 | 0.720 | 0.616 | 257.4 | 293.9 |
| hybrid-e5 | 0.610 | 0.653 | 0.758 | 0.627 | 0.504 | 256.8 | 278.6 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
