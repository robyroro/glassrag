# Benchmark: arguana

- Dataset: `arguana` (test), 8674 documents, 1406 queries (6 truncated to 4000 characters)
- Started: 2026-12-03T19:14:03.242154+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.417 | 0.534 | 0.664 | 0.341 | 0.203 | 27.1 | 30.9 |
| dense | 0.599 | 0.716 | 0.827 | 0.527 | 0.386 | 81.1 | 129.6 |
| hybrid | 0.548 | 0.673 | 0.784 | 0.473 | 0.328 | 82.9 | 133.8 |
| hybrid-rerank | 0.427 | 0.518 | 0.701 | 0.343 | 0.211 | 1893.7 | 2000.7 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
