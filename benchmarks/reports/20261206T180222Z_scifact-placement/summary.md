# Benchmark: scifact-placement

- Dataset: `scifact` (test), 5183 documents, 300 queries
- Started: 2026-12-06T18:02:22.082960+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| hybrid | 0.712 | 0.772 | 0.845 | 0.675 | 0.590 | 47.8 | 53.6 |
| graph | 0.705 | 0.778 | 0.852 | 0.666 | 0.590 | 52.2 | 60.3 |
| graph-placed | 0.712 | 0.762 | 0.845 | 0.675 | 0.590 | 50.4 | 58.8 |

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
