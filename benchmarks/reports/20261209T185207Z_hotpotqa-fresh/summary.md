# Benchmark: hotpotqa-fresh

- Dataset: `hotpotqa` (fresh), 66635 documents, 1000 queries
- Started: 2026-12-09T18:52:07.126901+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| single | 0.783 | 0.802 | 0.909 | 0.933 | 181.2 | 217.0 |
| default | 0.813 | 0.865 | 0.910 | 0.933 | 182.5 | 214.2 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
