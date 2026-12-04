# Benchmark: qasper-chunking

- Dataset: `qasper` (test), 416 documents, 1310 queries
- Started: 2026-12-03T21:41:30.225243+00:00
- Hardware: Windows-11-10.0.26320-SP0, 12 logical CPUs
- Ranking unit: documents (chunk hits mapped to their source document)

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 | Hit@1 | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| fixed-128-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.8 | 63.2 |
| fixed-128-bm25@corpus | 0.382 | 0.427 | 0.497 | 0.346 | 0.283 | 29.2 | 34.2 |
| fixed-128-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 68.7 | 72.7 |
| fixed-128-dense@corpus | 0.312 | 0.353 | 0.414 | 0.281 | 0.227 | 53.4 | 56.6 |
| fixed-128-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 75.3 | 87.9 |
| fixed-128-hybrid@corpus | 0.385 | 0.435 | 0.501 | 0.348 | 0.282 | 54.3 | 57.3 |
| fixed-256-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 48.6 | 53.9 |
| fixed-256-bm25@corpus | 0.384 | 0.426 | 0.495 | 0.350 | 0.290 | 24.9 | 31.1 |
| fixed-256-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 51.3 | 54.4 |
| fixed-256-dense@corpus | 0.299 | 0.349 | 0.400 | 0.267 | 0.214 | 42.2 | 45.3 |
| fixed-256-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 62.8 | 69.3 |
| fixed-256-hybrid@corpus | 0.377 | 0.427 | 0.495 | 0.339 | 0.273 | 42.9 | 45.6 |
| fixed-512-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 35.5 | 40.8 |
| fixed-512-bm25@corpus | 0.393 | 0.444 | 0.508 | 0.357 | 0.292 | 18.7 | 23.1 |
| fixed-512-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 35.7 | 38.3 |
| fixed-512-dense@corpus | 0.287 | 0.332 | 0.387 | 0.256 | 0.201 | 31.5 | 33.8 |
| fixed-512-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 47.5 | 52.4 |
| fixed-512-hybrid@corpus | 0.380 | 0.424 | 0.510 | 0.340 | 0.271 | 32.1 | 34.7 |
| recursive-256-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 46.9 | 65.0 |
| recursive-256-bm25@corpus | 0.391 | 0.430 | 0.507 | 0.355 | 0.297 | 23.8 | 27.6 |
| recursive-256-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 53.3 | 57.2 |
| recursive-256-dense@corpus | 0.311 | 0.359 | 0.413 | 0.279 | 0.221 | 42.0 | 46.4 |
| recursive-256-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.1 | 66.1 |
| recursive-256-hybrid@corpus | 0.381 | 0.435 | 0.503 | 0.343 | 0.273 | 40.9 | 44.3 |
| recursive-256-noheaders-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 46.8 | 66.6 |
| recursive-256-noheaders-bm25@corpus | 0.390 | 0.430 | 0.500 | 0.356 | 0.299 | 24.6 | 31.7 |
| recursive-256-noheaders-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 54.2 | 61.4 |
| recursive-256-noheaders-dense@corpus | 0.311 | 0.356 | 0.415 | 0.279 | 0.220 | 41.5 | 45.5 |
| recursive-256-noheaders-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 60.6 | 68.8 |
| recursive-256-noheaders-hybrid@corpus | 0.379 | 0.434 | 0.493 | 0.344 | 0.276 | 40.7 | 44.2 |
| sentence-256-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 43.6 | 50.4 |
| sentence-256-bm25@corpus | 0.389 | 0.435 | 0.502 | 0.354 | 0.296 | 22.6 | 26.4 |
| sentence-256-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 48.7 | 52.1 |
| sentence-256-dense@corpus | 0.307 | 0.356 | 0.416 | 0.274 | 0.218 | 39.3 | 43.0 |
| sentence-256-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 57.3 | 64.4 |
| sentence-256-hybrid@corpus | 0.379 | 0.423 | 0.502 | 0.340 | 0.276 | 38.8 | 41.9 |
| paragraph-256-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 43.7 | 47.8 |
| paragraph-256-bm25@corpus | 0.391 | 0.429 | 0.507 | 0.355 | 0.297 | 22.8 | 29.2 |
| paragraph-256-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 50.7 | 53.4 |
| paragraph-256-dense@corpus | 0.311 | 0.358 | 0.412 | 0.279 | 0.221 | 40.7 | 47.1 |
| paragraph-256-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 62.1 | 83.1 |
| paragraph-256-hybrid@corpus | 0.382 | 0.435 | 0.505 | 0.344 | 0.274 | 44.5 | 52.1 |
| structure-256-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 56.5 | 70.7 |
| structure-256-bm25@corpus | 0.391 | 0.430 | 0.499 | 0.357 | 0.301 | 27.0 | 30.6 |
| structure-256-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 61.4 | 69.9 |
| structure-256-dense@corpus | 0.321 | 0.362 | 0.427 | 0.288 | 0.231 | 44.7 | 47.9 |
| structure-256-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 64.6 | 73.9 |
| structure-256-hybrid@corpus | 0.385 | 0.441 | 0.495 | 0.351 | 0.285 | 44.5 | 48.1 |
| structure-512-bm25@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 44.1 | 49.0 |
| structure-512-bm25@corpus | 0.400 | 0.440 | 0.511 | 0.365 | 0.308 | 23.6 | 29.6 |
| structure-512-dense@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 47.2 | 51.0 |
| structure-512-dense@corpus | 0.317 | 0.353 | 0.429 | 0.282 | 0.227 | 38.8 | 42.4 |
| structure-512-hybrid@document | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 58.0 | 64.2 |
| structure-512-hybrid@corpus | 0.388 | 0.438 | 0.507 | 0.350 | 0.283 | 38.7 | 41.3 |

## Evidence within a token budget

1309 queries with evidence; 5138 of 5281 evidence passages located in the extracted text.

| Variant | Recall@256 | Recall@512 | Recall@1024 | Recall@2048 | Hit@2048 | Chunks |
|---|---:|---:|---:|---:|---:|---:|
| fixed-128-bm25@document | 0.250 | 0.411 | 0.619 | 0.803 | 0.871 | 16,475 |
| fixed-128-bm25@corpus | 0.067 | 0.114 | 0.181 | 0.243 | 0.284 | 16,475 |
| fixed-128-dense@document | 0.347 | 0.516 | 0.694 | 0.856 | 0.915 | 16,475 |
| fixed-128-dense@corpus | 0.074 | 0.118 | 0.164 | 0.221 | 0.260 | 16,475 |
| fixed-128-hybrid@document | 0.324 | 0.506 | 0.699 | 0.860 | 0.922 | 16,475 |
| fixed-128-hybrid@corpus | 0.091 | 0.142 | 0.199 | 0.269 | 0.309 | 16,475 |
| fixed-256-bm25@document | 0.222 | 0.386 | 0.602 | 0.806 | 0.856 | 8,312 |
| fixed-256-bm25@corpus | 0.057 | 0.111 | 0.175 | 0.245 | 0.271 | 8,312 |
| fixed-256-dense@document | 0.295 | 0.472 | 0.657 | 0.834 | 0.877 | 8,312 |
| fixed-256-dense@corpus | 0.069 | 0.109 | 0.157 | 0.206 | 0.223 | 8,312 |
| fixed-256-hybrid@document | 0.303 | 0.473 | 0.662 | 0.860 | 0.905 | 8,312 |
| fixed-256-hybrid@corpus | 0.083 | 0.134 | 0.198 | 0.263 | 0.290 | 8,312 |
| fixed-512-bm25@document | 0.160 | 0.322 | 0.548 | 0.788 | 0.834 | 4,229 |
| fixed-512-bm25@corpus | 0.044 | 0.092 | 0.166 | 0.231 | 0.253 | 4,229 |
| fixed-512-dense@document | 0.249 | 0.400 | 0.595 | 0.788 | 0.826 | 4,229 |
| fixed-512-dense@corpus | 0.052 | 0.082 | 0.126 | 0.176 | 0.187 | 4,229 |
| fixed-512-hybrid@document | 0.219 | 0.394 | 0.604 | 0.822 | 0.861 | 4,229 |
| fixed-512-hybrid@corpus | 0.062 | 0.117 | 0.170 | 0.230 | 0.249 | 4,229 |
| recursive-256-bm25@document | 0.251 | 0.439 | 0.651 | 0.842 | 0.882 | 9,356 |
| recursive-256-bm25@corpus | 0.071 | 0.127 | 0.194 | 0.275 | 0.302 | 9,356 |
| recursive-256-dense@document | 0.383 | 0.557 | 0.720 | 0.879 | 0.904 | 9,356 |
| recursive-256-dense@corpus | 0.087 | 0.137 | 0.192 | 0.243 | 0.265 | 9,356 |
| recursive-256-hybrid@document | 0.355 | 0.534 | 0.726 | 0.890 | 0.921 | 9,356 |
| recursive-256-hybrid@corpus | 0.100 | 0.160 | 0.241 | 0.306 | 0.332 | 9,356 |
| recursive-256-noheaders-bm25@document | 0.245 | 0.430 | 0.641 | 0.838 | 0.882 | 9,356 |
| recursive-256-noheaders-bm25@corpus | 0.071 | 0.126 | 0.182 | 0.247 | 0.275 | 9,356 |
| recursive-256-noheaders-dense@document | 0.396 | 0.553 | 0.713 | 0.883 | 0.916 | 9,356 |
| recursive-256-noheaders-dense@corpus | 0.097 | 0.144 | 0.193 | 0.244 | 0.267 | 9,356 |
| recursive-256-noheaders-hybrid@document | 0.353 | 0.528 | 0.725 | 0.881 | 0.919 | 9,356 |
| recursive-256-noheaders-hybrid@corpus | 0.108 | 0.169 | 0.229 | 0.281 | 0.309 | 9,356 |
| sentence-256-bm25@document | 0.230 | 0.403 | 0.604 | 0.815 | 0.860 | 8,392 |
| sentence-256-bm25@corpus | 0.065 | 0.120 | 0.184 | 0.252 | 0.277 | 8,392 |
| sentence-256-dense@document | 0.320 | 0.493 | 0.677 | 0.846 | 0.878 | 8,392 |
| sentence-256-dense@corpus | 0.075 | 0.117 | 0.166 | 0.220 | 0.241 | 8,392 |
| sentence-256-hybrid@document | 0.301 | 0.482 | 0.674 | 0.872 | 0.910 | 8,392 |
| sentence-256-hybrid@corpus | 0.093 | 0.140 | 0.197 | 0.273 | 0.300 | 8,392 |
| paragraph-256-bm25@document | 0.251 | 0.440 | 0.651 | 0.841 | 0.880 | 9,360 |
| paragraph-256-bm25@corpus | 0.071 | 0.127 | 0.196 | 0.273 | 0.299 | 9,360 |
| paragraph-256-dense@document | 0.383 | 0.557 | 0.721 | 0.880 | 0.906 | 9,360 |
| paragraph-256-dense@corpus | 0.088 | 0.137 | 0.192 | 0.243 | 0.266 | 9,360 |
| paragraph-256-hybrid@document | 0.354 | 0.533 | 0.727 | 0.890 | 0.921 | 9,360 |
| paragraph-256-hybrid@corpus | 0.101 | 0.161 | 0.243 | 0.306 | 0.332 | 9,360 |
| structure-256-bm25@document | 0.287 | 0.473 | 0.677 | 0.842 | 0.877 | 11,146 |
| structure-256-bm25@corpus | 0.082 | 0.141 | 0.212 | 0.281 | 0.306 | 11,146 |
| structure-256-dense@document | 0.461 | 0.603 | 0.761 | 0.902 | 0.927 | 11,146 |
| structure-256-dense@corpus | 0.118 | 0.159 | 0.215 | 0.268 | 0.292 | 11,146 |
| structure-256-hybrid@document | 0.419 | 0.585 | 0.753 | 0.900 | 0.927 | 11,146 |
| structure-256-hybrid@corpus | 0.126 | 0.185 | 0.253 | 0.310 | 0.337 | 11,146 |
| structure-512-bm25@document | 0.256 | 0.420 | 0.631 | 0.830 | 0.861 | 7,387 |
| structure-512-bm25@corpus | 0.071 | 0.126 | 0.191 | 0.265 | 0.280 | 7,387 |
| structure-512-dense@document | 0.423 | 0.571 | 0.734 | 0.879 | 0.903 | 7,387 |
| structure-512-dense@corpus | 0.094 | 0.137 | 0.188 | 0.247 | 0.264 | 7,387 |
| structure-512-hybrid@document | 0.368 | 0.539 | 0.719 | 0.883 | 0.908 | 7,387 |
| structure-512-hybrid@corpus | 0.111 | 0.169 | 0.230 | 0.302 | 0.322 | 7,387 |

Recall@B: chunks in rank order fill B tokens (the last one cut proportionally); mean fraction of the evidence characters they contain, best annotator. Hit@B: some passage at least half covered.

Retrieval latency is wall-clock time per query over all retrieval stages, in-process.
Answer metrics are deterministic string comparisons; no model judges the answers.
See `manifest.json` for exact configuration, versions and model revisions.
