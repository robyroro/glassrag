# Benchmark: scifact-protect

- Dataset: `scifact` (test), 5183 documents, 300 queries
- Started: 2026-12-09T15:22:39.890491+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| hybrid | 0.677 | 0.749 | 0.661 | 0.590 | 38.2 | 43.2 |
| graph | 0.679 | 0.754 | 0.662 | 0.590 | 40.2 | 45.7 |
| protected | 0.677 | 0.749 | 0.661 | 0.590 | 39.7 | 45.1 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
