# Benchmark: miracl-sw

- Dataset: `miracl-sw` (dev), 131924 documents, 482 queries
- Started: 2026-12-03T21:22:41.627087+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.422 | 0.454 | 0.555 | 0.430 | 0.315 | 130.7 | 141.4 |
| dense | 0.201 | 0.200 | 0.280 | 0.216 | 0.151 | 185.7 | 199.7 |
| hybrid | 0.368 | 0.389 | 0.520 | 0.375 | 0.268 | 187.4 | 200.4 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
