# Benchmark: nfcorpus

- Dataset: `nfcorpus` (test), 3633 documents, 323 queries
- Started: 2026-12-03T18:57:19.935939+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.299 | 0.118 | 0.149 | 0.496 | 0.406 | 18.4 | 22.6 |
| dense | 0.344 | 0.130 | 0.159 | 0.540 | 0.452 | 27.4 | 30.4 |
| hybrid | 0.359 | 0.137 | 0.173 | 0.569 | 0.489 | 28.5 | 33.6 |
| hybrid-rerank | 0.368 | 0.139 | 0.174 | 0.592 | 0.511 | 1176.1 | 1369.6 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
