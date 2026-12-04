# Benchmark: qasper-context

- Dataset: `qasper` (test), 416 documents, 1310 queries
- Started: 2026-12-04T01:40:09.265225+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| default@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.2 | 64.9 |
| default@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 39.1 | 41.4 |
| nocap@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.4 | 65.3 |
| nocap@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 39.0 | 41.4 |
| lexical-w0.3@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.4 | 65.3 |
| lexical-w0.3@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 38.8 | 41.3 |
| lexical-w0@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.1 | 65.2 |
| lexical-w0@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 38.9 | 41.4 |
| lexical-w0.6@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.1 | 65.1 |
| lexical-w0.6@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 38.8 | 41.7 |
| dense-w0.3@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.2 | 64.6 |
| dense-w0.3@corpus | 0.380 | 0.434 | 0.498 | 0.343 | 0.273 | 39.1 | 41.5 |

## Evidence in the assembled context

| Variant | Recall@512 | Recall@1024 | Recall@2048 | Hit@512 | Hit@1024 | Hit@2048 | Chunks@512 | Chunks@1024 | Chunks@2048 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| default@document | 0.523 | 0.593 | 0.593 | 0.587 | 0.653 | 0.653 | 2.8 | 3.0 | 3.0 |
| default@corpus | 0.157 | 0.218 | 0.258 | 0.176 | 0.242 | 0.287 | 2.9 | 5.4 | 10.2 |
| nocap@document | 0.525 | 0.722 | 0.889 | 0.588 | 0.776 | 0.921 | 2.9 | 5.3 | 10.3 |
| nocap@corpus | 0.157 | 0.238 | 0.305 | 0.176 | 0.262 | 0.332 | 2.9 | 5.4 | 10.6 |
| lexical-w0.3@document | 0.456 | 0.677 | 0.886 | 0.526 | 0.759 | 0.925 | 8.9 | 11.4 | 14.3 |
| lexical-w0.3@corpus | 0.123 | 0.202 | 0.298 | 0.136 | 0.241 | 0.332 | 11.6 | 15.1 | 18.1 |
| lexical-w0@document | 0.410 | 0.638 | 0.874 | 0.446 | 0.720 | 0.924 | 10.4 | 12.7 | 14.7 |
| lexical-w0@corpus | 0.100 | 0.161 | 0.277 | 0.095 | 0.191 | 0.323 | 13.5 | 16.9 | 18.9 |
| lexical-w0.6@document | 0.516 | 0.725 | 0.890 | 0.595 | 0.784 | 0.927 | 6.8 | 8.9 | 13.0 |
| lexical-w0.6@corpus | 0.157 | 0.244 | 0.310 | 0.186 | 0.271 | 0.335 | 7.5 | 10.2 | 15.1 |
| dense-w0.3@document | 0.489 | 0.684 | 0.876 | 0.594 | 0.791 | 0.945 | 9.0 | 12.0 | 15.8 |
| dense-w0.3@corpus | 0.152 | 0.222 | 0.293 | 0.179 | 0.268 | 0.338 | 10.4 | 13.9 | 18.2 |

Recall@B: fraction of the evidence characters inside the context the assembler builds within B tokens (best annotator); Hit@B: some passage at least half covered; Chunks@B: context items (whole, truncated or compressed chunks).

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
