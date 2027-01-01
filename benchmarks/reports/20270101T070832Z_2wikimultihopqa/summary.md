# Benchmark: 2wikimultihopqa

- Dataset: `2wikimultihopqa` (dev), 54957 documents, 1000 queries
- Started: 2027-01-01T07:08:32.343056+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| single | 0.743 | 0.691 | 0.978 | 0.993 | 179.2 | 273.8 |
| default | 0.798 | 0.799 | 0.978 | 0.993 | 152.6 | 238.1 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
