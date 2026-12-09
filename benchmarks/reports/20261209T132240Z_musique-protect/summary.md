# Benchmark: musique-protect

- Dataset: `musique` (dev), 21100 documents, 500 queries
- Started: 2026-12-09T13:22:40.453131+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@5 | Recall@5 | MRR@5 | Hit@2 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| single | 0.517 | 0.493 | 0.761 | 0.776 | 73.5 | 90.1 |
| graph | 0.531 | 0.523 | 0.763 | 0.776 | 70.7 | 82.8 |
| protected | 0.531 | 0.522 | 0.762 | 0.776 | 73.8 | 91.5 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
