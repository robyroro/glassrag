# Benchmark: smoke-retrieval

- Dataset: `smoke` (test), 17 documents, 30 queries
- Started: 2026-11-29T17:04:33.716991+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.7 | 2.4 |
| dense-bge-small | 0.979 | 1.000 | 1.000 | 0.972 | 0.963 | 13.7 | 16.5 |
| hybrid-rrf | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 14.1 | 17.0 |
| hybrid-rrf-rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 446.4 | 545.4 |
| dense-multilingual-minilm | 0.949 | 1.000 | 1.000 | 0.932 | 0.889 | 9.2 | 11.0 |
| hybrid-multilingual-minilm | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 9.5 | 11.7 |

Latency is wall-clock retrieval time per query (all stages), measured in-process.
See `manifest.json` for exact configuration, versions and model revisions.
