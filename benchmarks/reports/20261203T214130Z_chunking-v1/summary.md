# Benchmark suite: chunking-v1

Chunking strategies on Qasper: evidence recall within a 1,024-token budget.

- Started: 2026-12-03T21:41:30.224578+00:00; finished: 2026-12-04T00:42:57.187538+00:00
- Commit: c07530a8adf826d7f540e0fb83f0a2f4ad083dda
- Primary metric: evidence_Recall@1024; baseline variant: `recursive-256-hybrid@document`

## evidence_Recall@1024

| Benchmark | Docs | Queries | fixed-128-bm25@document | fixed-128-bm25@corpus | fixed-128-dense@document | fixed-128-dense@corpus | fixed-128-hybrid@document | fixed-128-hybrid@corpus | fixed-256-bm25@document | fixed-256-bm25@corpus | fixed-256-dense@document | fixed-256-dense@corpus | fixed-256-hybrid@document | fixed-256-hybrid@corpus | fixed-512-bm25@document | fixed-512-bm25@corpus | fixed-512-dense@document | fixed-512-dense@corpus | fixed-512-hybrid@document | fixed-512-hybrid@corpus | recursive-256-bm25@document | recursive-256-bm25@corpus | recursive-256-dense@document | recursive-256-dense@corpus | recursive-256-hybrid@document | recursive-256-hybrid@corpus | recursive-256-noheaders-bm25@document | recursive-256-noheaders-bm25@corpus | recursive-256-noheaders-dense@document | recursive-256-noheaders-dense@corpus | recursive-256-noheaders-hybrid@document | recursive-256-noheaders-hybrid@corpus | sentence-256-bm25@document | sentence-256-bm25@corpus | sentence-256-dense@document | sentence-256-dense@corpus | sentence-256-hybrid@document | sentence-256-hybrid@corpus | paragraph-256-bm25@document | paragraph-256-bm25@corpus | paragraph-256-dense@document | paragraph-256-dense@corpus | paragraph-256-hybrid@document | paragraph-256-hybrid@corpus | structure-256-bm25@document | structure-256-bm25@corpus | structure-256-dense@document | structure-256-dense@corpus | structure-256-hybrid@document | structure-256-hybrid@corpus | structure-512-bm25@document | structure-512-bm25@corpus | structure-512-dense@document | structure-512-dense@corpus | structure-512-hybrid@document | structure-512-hybrid@corpus |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| qasper-chunking | 416 | 1,310 | 0.619 | 0.181 | 0.694 | 0.164 | 0.699 | 0.199 | 0.602 | 0.175 | 0.657 | 0.157 | 0.662 | 0.198 | 0.548 | 0.166 | 0.595 | 0.126 | 0.604 | 0.170 | 0.651 | 0.194 | 0.720 | 0.192 | 0.726 | 0.241 | 0.641 | 0.182 | 0.713 | 0.193 | 0.725 | 0.229 | 0.604 | 0.184 | 0.677 | 0.166 | 0.674 | 0.197 | 0.651 | 0.196 | 0.721 | 0.192 | 0.727 | 0.243 | 0.677 | 0.212 | **0.761** | 0.215 | 0.753 | 0.253 | 0.631 | 0.191 | 0.734 | 0.188 | 0.719 | 0.230 |
| *Macro average* | | | 0.619 | 0.181 | 0.694 | 0.164 | 0.699 | 0.199 | 0.602 | 0.175 | 0.657 | 0.157 | 0.662 | 0.198 | 0.548 | 0.166 | 0.595 | 0.126 | 0.604 | 0.170 | 0.651 | 0.194 | 0.720 | 0.192 | 0.726 | 0.241 | 0.641 | 0.182 | 0.713 | 0.193 | 0.725 | 0.229 | 0.604 | 0.184 | 0.677 | 0.166 | 0.674 | 0.197 | 0.651 | 0.196 | 0.721 | 0.192 | 0.727 | 0.243 | 0.677 | 0.212 | 0.761 | 0.215 | 0.753 | 0.253 | 0.631 | 0.191 | 0.734 | 0.188 | 0.719 | 0.230 |

Bold: best variant per benchmark. A macro average over fewer benchmarks than the suite has shows their number in parentheses, and is not comparable with the others.

## Against the baseline (`recursive-256-hybrid@document`)

| Benchmark | Variant | Queries | Difference | 95% interval | p | p (Holm) |
|---|---|---:|---:|---|---:|---:|
| qasper-chunking | fixed-128-bm25@document | 1309 | -0.107 * | [-0.128, -0.086] | <0.001 | 0.005 |
| qasper-chunking | fixed-128-bm25@corpus | 1309 | -0.545 * | [-0.570, -0.519] | <0.001 | 0.005 |
| qasper-chunking | fixed-128-dense@document | 1309 | -0.032 * | [-0.054, -0.011] | 0.006 | 0.046 |
| qasper-chunking | fixed-128-dense@corpus | 1309 | -0.562 * | [-0.587, -0.535] | <0.001 | 0.005 |
| qasper-chunking | fixed-128-hybrid@document | 1309 | -0.027 * | [-0.045, -0.008] | 0.005 | 0.043 |
| qasper-chunking | fixed-128-hybrid@corpus | 1309 | -0.527 * | [-0.552, -0.501] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-bm25@document | 1309 | -0.124 * | [-0.147, -0.102] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-bm25@corpus | 1309 | -0.551 * | [-0.577, -0.525] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-dense@document | 1309 | -0.069 * | [-0.092, -0.046] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-dense@corpus | 1309 | -0.569 * | [-0.595, -0.542] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-hybrid@document | 1309 | -0.064 * | [-0.083, -0.044] | <0.001 | 0.005 |
| qasper-chunking | fixed-256-hybrid@corpus | 1309 | -0.528 * | [-0.554, -0.502] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-bm25@document | 1309 | -0.178 * | [-0.204, -0.152] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-bm25@corpus | 1309 | -0.560 * | [-0.587, -0.534] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-dense@document | 1309 | -0.132 * | [-0.156, -0.106] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-dense@corpus | 1309 | -0.600 * | [-0.626, -0.573] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-hybrid@document | 1309 | -0.122 * | [-0.146, -0.098] | <0.001 | 0.005 |
| qasper-chunking | fixed-512-hybrid@corpus | 1309 | -0.556 * | [-0.581, -0.530] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-bm25@document | 1309 | -0.075 * | [-0.094, -0.055] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-bm25@corpus | 1309 | -0.532 * | [-0.558, -0.505] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-dense@document | 1309 | -0.006 | [-0.025, +0.013] | 0.555 | 1.000 |
| qasper-chunking | recursive-256-dense@corpus | 1309 | -0.534 * | [-0.560, -0.508] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-hybrid@corpus | 1309 | -0.485 * | [-0.511, -0.459] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-noheaders-bm25@document | 1309 | -0.085 * | [-0.106, -0.065] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-noheaders-bm25@corpus | 1309 | -0.544 * | [-0.570, -0.518] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-noheaders-dense@document | 1309 | -0.013 | [-0.033, +0.007] | 0.204 | 1.000 |
| qasper-chunking | recursive-256-noheaders-dense@corpus | 1309 | -0.533 * | [-0.559, -0.506] | <0.001 | 0.005 |
| qasper-chunking | recursive-256-noheaders-hybrid@document | 1309 | -0.001 | [-0.015, +0.013] | 0.848 | 1.000 |
| qasper-chunking | recursive-256-noheaders-hybrid@corpus | 1309 | -0.497 * | [-0.523, -0.470] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-bm25@document | 1309 | -0.122 * | [-0.144, -0.100] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-bm25@corpus | 1309 | -0.542 * | [-0.568, -0.516] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-dense@document | 1309 | -0.049 * | [-0.072, -0.027] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-dense@corpus | 1309 | -0.560 * | [-0.586, -0.533] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-hybrid@document | 1309 | -0.052 * | [-0.071, -0.034] | <0.001 | 0.005 |
| qasper-chunking | sentence-256-hybrid@corpus | 1309 | -0.529 * | [-0.554, -0.502] | <0.001 | 0.005 |
| qasper-chunking | paragraph-256-bm25@document | 1309 | -0.075 * | [-0.095, -0.055] | <0.001 | 0.005 |
| qasper-chunking | paragraph-256-bm25@corpus | 1309 | -0.530 * | [-0.556, -0.504] | <0.001 | 0.005 |
| qasper-chunking | paragraph-256-dense@document | 1309 | -0.005 | [-0.024, +0.015] | 0.631 | 1.000 |
| qasper-chunking | paragraph-256-dense@corpus | 1309 | -0.534 * | [-0.560, -0.507] | <0.001 | 0.005 |
| qasper-chunking | paragraph-256-hybrid@document | 1309 | +0.001 | [-0.001, +0.003] | 0.354 | 1.000 |
| qasper-chunking | paragraph-256-hybrid@corpus | 1309 | -0.483 * | [-0.510, -0.458] | <0.001 | 0.005 |
| qasper-chunking | structure-256-bm25@document | 1309 | -0.049 * | [-0.070, -0.028] | <0.001 | 0.005 |
| qasper-chunking | structure-256-bm25@corpus | 1309 | -0.514 * | [-0.541, -0.486] | <0.001 | 0.005 |
| qasper-chunking | structure-256-dense@document | 1309 | +0.035 * | [+0.015, +0.056] | <0.001 | 0.010 |
| qasper-chunking | structure-256-dense@corpus | 1309 | -0.511 * | [-0.538, -0.483] | <0.001 | 0.005 |
| qasper-chunking | structure-256-hybrid@document | 1309 | +0.027 * | [+0.012, +0.043] | 0.001 | 0.012 |
| qasper-chunking | structure-256-hybrid@corpus | 1309 | -0.473 * | [-0.500, -0.446] | <0.001 | 0.005 |
| qasper-chunking | structure-512-bm25@document | 1309 | -0.095 * | [-0.117, -0.072] | <0.001 | 0.005 |
| qasper-chunking | structure-512-bm25@corpus | 1309 | -0.535 * | [-0.561, -0.507] | <0.001 | 0.005 |
| qasper-chunking | structure-512-dense@document | 1309 | +0.008 | [-0.015, +0.032] | 0.519 | 1.000 |
| qasper-chunking | structure-512-dense@corpus | 1309 | -0.538 * | [-0.566, -0.510] | <0.001 | 0.005 |
| qasper-chunking | structure-512-hybrid@document | 1309 | -0.007 | [-0.027, +0.013] | 0.507 | 1.000 |
| qasper-chunking | structure-512-hybrid@corpus | 1309 | -0.496 * | [-0.523, -0.468] | <0.001 | 0.005 |

Difference = variant - baseline in per-query evidence_Recall@1024. Interval: paired bootstrap (10,000 resamples). p: two-sided paired randomization test (10,000 sign flips); p (Holm): adjusted over all comparisons in this table; * marks p (Holm) < 0.05.

## Datasets and models

| Benchmark | Dataset | Split | Catalog | Models per variant | Report |
|---|---|---|---|---|---|
| qasper-chunking | qasper | test | matches (qasper) | fixed-128-bm25@document: BAAI/bge-small-en-v1.5; fixed-128-bm25@corpus: BAAI/bge-small-en-v1.5; fixed-128-dense@document: BAAI/bge-small-en-v1.5; fixed-128-dense@corpus: BAAI/bge-small-en-v1.5; fixed-128-hybrid@document: BAAI/bge-small-en-v1.5; fixed-128-hybrid@corpus: BAAI/bge-small-en-v1.5; fixed-256-bm25@document: BAAI/bge-small-en-v1.5; fixed-256-bm25@corpus: BAAI/bge-small-en-v1.5; fixed-256-dense@document: BAAI/bge-small-en-v1.5; fixed-256-dense@corpus: BAAI/bge-small-en-v1.5; fixed-256-hybrid@document: BAAI/bge-small-en-v1.5; fixed-256-hybrid@corpus: BAAI/bge-small-en-v1.5; fixed-512-bm25@document: BAAI/bge-small-en-v1.5; fixed-512-bm25@corpus: BAAI/bge-small-en-v1.5; fixed-512-dense@document: BAAI/bge-small-en-v1.5; fixed-512-dense@corpus: BAAI/bge-small-en-v1.5; fixed-512-hybrid@document: BAAI/bge-small-en-v1.5; fixed-512-hybrid@corpus: BAAI/bge-small-en-v1.5; recursive-256-bm25@document: BAAI/bge-small-en-v1.5; recursive-256-bm25@corpus: BAAI/bge-small-en-v1.5; recursive-256-dense@document: BAAI/bge-small-en-v1.5; recursive-256-dense@corpus: BAAI/bge-small-en-v1.5; recursive-256-hybrid@document: BAAI/bge-small-en-v1.5; recursive-256-hybrid@corpus: BAAI/bge-small-en-v1.5; recursive-256-noheaders-bm25@document: BAAI/bge-small-en-v1.5; recursive-256-noheaders-bm25@corpus: BAAI/bge-small-en-v1.5; recursive-256-noheaders-dense@document: BAAI/bge-small-en-v1.5; recursive-256-noheaders-dense@corpus: BAAI/bge-small-en-v1.5; recursive-256-noheaders-hybrid@document: BAAI/bge-small-en-v1.5; recursive-256-noheaders-hybrid@corpus: BAAI/bge-small-en-v1.5; sentence-256-bm25@document: BAAI/bge-small-en-v1.5; sentence-256-bm25@corpus: BAAI/bge-small-en-v1.5; sentence-256-dense@document: BAAI/bge-small-en-v1.5; sentence-256-dense@corpus: BAAI/bge-small-en-v1.5; sentence-256-hybrid@document: BAAI/bge-small-en-v1.5; sentence-256-hybrid@corpus: BAAI/bge-small-en-v1.5; paragraph-256-bm25@document: BAAI/bge-small-en-v1.5; paragraph-256-bm25@corpus: BAAI/bge-small-en-v1.5; paragraph-256-dense@document: BAAI/bge-small-en-v1.5; paragraph-256-dense@corpus: BAAI/bge-small-en-v1.5; paragraph-256-hybrid@document: BAAI/bge-small-en-v1.5; paragraph-256-hybrid@corpus: BAAI/bge-small-en-v1.5; structure-256-bm25@document: BAAI/bge-small-en-v1.5; structure-256-bm25@corpus: BAAI/bge-small-en-v1.5; structure-256-dense@document: BAAI/bge-small-en-v1.5; structure-256-dense@corpus: BAAI/bge-small-en-v1.5; structure-256-hybrid@document: BAAI/bge-small-en-v1.5; structure-256-hybrid@corpus: BAAI/bge-small-en-v1.5; structure-512-bm25@document: BAAI/bge-small-en-v1.5; structure-512-bm25@corpus: BAAI/bge-small-en-v1.5; structure-512-dense@document: BAAI/bge-small-en-v1.5; structure-512-dense@corpus: BAAI/bge-small-en-v1.5; structure-512-hybrid@document: BAAI/bge-small-en-v1.5; structure-512-hybrid@corpus: BAAI/bge-small-en-v1.5 | [20261203T214130Z_qasper-chunking](20261203T214130Z_qasper-chunking/summary.md) |

Each benchmark's own summary has the full metric table, latency and indexing figures. See `suite.json` and each `manifest.json` for exact settings, versions and fingerprints.
