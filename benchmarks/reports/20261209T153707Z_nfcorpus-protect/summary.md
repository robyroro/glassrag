# Benchmark: nfcorpus-protect

- Dataset: `nfcorpus` (test), 3633 documents, 323 queries
- Started: 2026-12-09T15:37:07.669672+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| hybrid | 0.357 | 0.124 | 0.558 | 0.489 | 30.3 | 33.4 |
| graph | 0.351 | 0.124 | 0.555 | 0.489 | 31.2 | 35.6 |
| protected | 0.358 | 0.124 | 0.558 | 0.489 | 30.9 | 33.6 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
