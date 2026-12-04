# Benchmark suite: multilingual-v2

MIRACL Swahili and Yoruba: BM25, potion-multilingual-128M and multilingual-e5-small.

- Started: 2026-12-04T05:45:10.827306+00:00; finished: 2026-12-04T08:42:15.309009+00:00
- Commit: 5a490aa7444387d6c9a06eec83c6d13613ea0e8a
- Primary metric: nDCG@10; baseline variant: `bm25`

## nDCG@10

| Benchmark | Docs | Queries | bm25 | dense-potion | hybrid-potion | dense-e5 | hybrid-e5 |
|---|---:|---:|---:|---:|---:|---:|---:|
| miracl-sw-e5 | 131,924 | 482 | 0.422 | 0.201 | 0.368 | **0.681** | 0.610 |
| miracl-yo-e5 | 49,043 | 119 | 0.505 | 0.286 | 0.422 | 0.460 | **0.633** |
| *Macro average* | | | 0.464 | 0.243 | 0.395 | 0.571 | 0.621 |

Bold: best variant per benchmark. A macro average over fewer benchmarks than the suite has shows their number in parentheses, and is not comparable with the others.

## Against the baseline (`bm25`)

| Benchmark | Variant | Queries | Difference | 95% interval | p | p (Holm) |
|---|---|---:|---:|---|---:|---:|
| miracl-sw-e5 | dense-potion | 482 | -0.221 * | [-0.254, -0.189] | <0.001 | <0.001 |
| miracl-sw-e5 | hybrid-potion | 482 | -0.054 * | [-0.078, -0.030] | <0.001 | <0.001 |
| miracl-sw-e5 | dense-e5 | 482 | +0.259 * | [+0.224, +0.295] | <0.001 | <0.001 |
| miracl-sw-e5 | hybrid-e5 | 482 | +0.188 * | [+0.167, +0.210] | <0.001 | <0.001 |
| miracl-yo-e5 | dense-potion | 119 | -0.219 * | [-0.309, -0.129] | <0.001 | <0.001 |
| miracl-yo-e5 | hybrid-potion | 119 | -0.083 * | [-0.147, -0.020] | 0.012 | 0.024 |
| miracl-yo-e5 | dense-e5 | 119 | -0.045 | [-0.134, +0.045] | 0.327 | 0.327 |
| miracl-yo-e5 | hybrid-e5 | 119 | +0.128 * | [+0.076, +0.182] | <0.001 | <0.001 |

Difference = variant - baseline in per-query nDCG@10. Interval: paired bootstrap (10,000 resamples). p: two-sided paired randomization test (10,000 sign flips); p (Holm): adjusted over all comparisons in this table; * marks p (Holm) < 0.05.

## Datasets and models

| Benchmark | Dataset | Split | Catalog | Models per variant | Report |
|---|---|---|---|---|---|
| miracl-sw-e5 | miracl-sw | dev | matches (miracl-sw) | bm25: minishlab/potion-multilingual-128M; dense-potion: minishlab/potion-multilingual-128M; hybrid-potion: minishlab/potion-multilingual-128M; dense-e5: intfloat/multilingual-e5-small; hybrid-e5: intfloat/multilingual-e5-small | [20261204T054510Z_miracl-sw-e5](20261204T054510Z_miracl-sw-e5/summary.md) |
| miracl-yo-e5 | miracl-yo | dev | matches (miracl-yo) | bm25: minishlab/potion-multilingual-128M; dense-potion: minishlab/potion-multilingual-128M; hybrid-potion: minishlab/potion-multilingual-128M; dense-e5: intfloat/multilingual-e5-small; hybrid-e5: intfloat/multilingual-e5-small | [20261204T074135Z_miracl-yo-e5](20261204T074135Z_miracl-yo-e5/summary.md) |

Each benchmark's own summary has the full metric table, latency and indexing figures. See `suite.json` and each `manifest.json` for exact settings, versions and fingerprints.
