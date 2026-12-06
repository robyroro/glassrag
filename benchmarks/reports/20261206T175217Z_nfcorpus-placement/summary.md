# Benchmark: nfcorpus-placement

- Dataset: `nfcorpus` (test), 3633 documents, 323 queries
- Started: 2026-12-06T17:52:17.351989+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| hybrid | 0.359 | 0.137 | 0.173 | 0.569 | 0.489 | 27.2 | 32.0 |
| graph | 0.348 | 0.132 | 0.171 | 0.564 | 0.489 | 28.5 | 34.6 |
| graph-placed | 0.358 | 0.135 | 0.174 | 0.569 | 0.489 | 29.3 | 33.8 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
