# Benchmark: qasper-depth

- Dataset: `qasper` (test), 416 documents, 1310 queries
- Started: 2026-12-04T00:43:10.407684+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| top3@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.6 | 64.6 |
| top5@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.9 | 64.7 |
| top8@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.9 | 65.3 |
| top12@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.0 | 65.1 |
| adaptive-0.3@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.8 | 64.9 |
| adaptive-0.5@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.8 | 64.6 |
| adaptive-0.7@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.0 | 64.8 |
| rerank-top5@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 784.2 | 1147.1 |
| rerank-adaptive-0.5@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 786.6 | 1152.6 |

## Evidence in the returned hits

| Variant | Hits | Tokens | Evidence recall | Evidence hit |
|---|---:|---:|---:|---:|
| top3@document | 3.00 | 613 | 0.593 | 0.653 |
| top5@document | 5.00 | 1018 | 0.728 | 0.784 |
| top8@document | 7.95 | 1618 | 0.849 | 0.886 |
| top12@document | 11.76 | 2383 | 0.929 | 0.953 |
| adaptive-0.3@document | 9.21 | 1867 | 0.869 | 0.901 |
| adaptive-0.5@document | 6.35 | 1287 | 0.767 | 0.814 |
| adaptive-0.7@document | 3.71 | 755 | 0.649 | 0.701 |
| rerank-top5@document | 5.00 | 1011 | 0.772 | 0.826 |
| rerank-adaptive-0.5@document | 3.55 | 710 | 0.626 | 0.688 |

Means over the queries with evidence: hits and tokens returned, and the fraction of evidence characters inside them (best annotator), with no budget.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
