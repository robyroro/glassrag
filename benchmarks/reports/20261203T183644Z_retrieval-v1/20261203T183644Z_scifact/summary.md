# Benchmark: scifact

- Dataset: `scifact` (test), 5183 documents, 300 queries
- Started: 2026-12-03T18:36:44.899501+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.665 | 0.716 | 0.781 | 0.637 | 0.550 | 18.2 | 20.4 |
| dense | 0.719 | 0.777 | 0.840 | 0.684 | 0.603 | 35.6 | 40.4 |
| hybrid | 0.713 | 0.772 | 0.845 | 0.675 | 0.590 | 36.4 | 41.0 |
| hybrid-rerank | 0.705 | 0.758 | 0.842 | 0.670 | 0.580 | 1279.5 | 1486.4 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
