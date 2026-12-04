# Benchmark: scidocs

- Dataset: `scidocs` (test), 25657 documents, 1000 queries
- Started: 2026-12-03T20:14:33.080264+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.147 | 0.107 | 0.153 | 0.262 | 0.181 | 69.3 | 83.5 |
| dense | 0.198 | 0.148 | 0.209 | 0.338 | 0.228 | 101.2 | 109.9 |
| hybrid | 0.190 | 0.141 | 0.197 | 0.329 | 0.219 | 101.5 | 109.9 |
| hybrid-rerank | 0.177 | 0.129 | 0.188 | 0.304 | 0.205 | 1007.4 | 1133.7 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
