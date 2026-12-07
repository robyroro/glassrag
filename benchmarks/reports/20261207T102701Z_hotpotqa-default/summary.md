# Benchmark: hotpotqa-default

- Dataset: `hotpotqa` (dev), 66635 documents, 500 queries
- Started: 2026-12-07T10:27:01.823556+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| single | 0.802 | 0.820 | 0.924 | 0.948 | 179.8 | 263.1 |
| graph | 0.826 | 0.870 | 0.925 | 0.948 | 179.3 | 372.6 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
