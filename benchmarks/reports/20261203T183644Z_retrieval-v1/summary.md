# Benchmark suite: retrieval-v1

Retrieval baselines on BEIR SciFact, NFCorpus, ArguAna, SCIDOCS and MIRACL Swahili and Yoruba.

- Started: 2026-12-03T18:36:44.898844+00:00; finished: 2026-12-03T21:41:25.042035+00:00
- Commit: 51dc8774bdf03caa928a0df132db2e07b7e785a0
- Primary metric: nDCG@10; baseline variant: `bm25`

## nDCG@10

| Benchmark | Docs | Queries | bm25 | dense | hybrid | hybrid-rerank |
|---|---:|---:|---:|---:|---:|---:|
| scifact | 5,183 | 300 | 0.665 | **0.719** | 0.713 | 0.705 |
| nfcorpus | 3,633 | 323 | 0.299 | 0.344 | 0.359 | **0.368** |
| arguana | 8,674 | 1,406 | 0.417 | **0.599** | 0.548 | 0.427 |
| scidocs | 25,657 | 1,000 | 0.147 | **0.198** | 0.190 | 0.177 |
| miracl-sw | 131,924 | 482 | **0.422** | 0.201 | 0.368 | - |
| miracl-yo | 49,043 | 119 | **0.505** | 0.286 | 0.422 | - |
| *Macro average* | | | 0.409 | 0.391 | 0.433 | 0.419 (4) |

Bold: best variant per benchmark. A macro average over fewer benchmarks than the suite has shows their number in parentheses, and is not comparable with the others.

## Against the baseline (`bm25`)

| Benchmark | Variant | Queries | Difference | 95% interval | p | p (Holm) |
|---|---|---:|---:|---|---:|---:|
| scifact | dense | 300 | +0.053 * | [+0.014, +0.093] | 0.009 | 0.036 |
| scifact | hybrid | 300 | +0.047 * | [+0.023, +0.072] | <0.001 | 0.002 |
| scifact | hybrid-rerank | 300 | +0.039 * | [+0.006, +0.073] | 0.024 | 0.049 |
| nfcorpus | dense | 323 | +0.045 * | [+0.022, +0.067] | <0.001 | 0.002 |
| nfcorpus | hybrid | 323 | +0.060 * | [+0.045, +0.075] | <0.001 | 0.002 |
| nfcorpus | hybrid-rerank | 323 | +0.069 * | [+0.054, +0.084] | <0.001 | 0.002 |
| arguana | dense | 1406 | +0.181 * | [+0.162, +0.201] | <0.001 | 0.002 |
| arguana | hybrid | 1406 | +0.130 * | [+0.118, +0.142] | <0.001 | 0.002 |
| arguana | hybrid-rerank | 1406 | +0.010 | [-0.010, +0.029] | 0.321 | 0.321 |
| scidocs | dense | 1000 | +0.051 * | [+0.041, +0.061] | <0.001 | 0.002 |
| scidocs | hybrid | 1000 | +0.043 * | [+0.036, +0.049] | <0.001 | 0.002 |
| scidocs | hybrid-rerank | 1000 | +0.030 * | [+0.022, +0.037] | <0.001 | 0.002 |
| miracl-sw | dense | 482 | -0.221 * | [-0.254, -0.189] | <0.001 | 0.002 |
| miracl-sw | hybrid | 482 | -0.054 * | [-0.078, -0.030] | <0.001 | 0.002 |
| miracl-yo | dense | 119 | -0.219 * | [-0.309, -0.129] | <0.001 | 0.002 |
| miracl-yo | hybrid | 119 | -0.083 * | [-0.147, -0.020] | 0.012 | 0.036 |

Difference = variant - baseline in per-query nDCG@10. Interval: paired bootstrap (10,000 resamples). p: two-sided paired randomization test (10,000 sign flips); p (Holm): adjusted over all comparisons in this table; * marks p (Holm) < 0.05.

## Datasets and models

| Benchmark | Dataset | Split | Catalog | Models per variant | Report |
|---|---|---|---|---|---|
| scifact | scifact | test | matches (scifact) | bm25: BAAI/bge-small-en-v1.5; dense: BAAI/bge-small-en-v1.5; hybrid: BAAI/bge-small-en-v1.5; hybrid-rerank: BAAI/bge-small-en-v1.5, rerank Xenova/ms-marco-MiniLM-L-6-v2 | [20261203T183644Z_scifact](20261203T183644Z_scifact/summary.md) |
| nfcorpus | nfcorpus | test | matches (nfcorpus) | bm25: BAAI/bge-small-en-v1.5; dense: BAAI/bge-small-en-v1.5; hybrid: BAAI/bge-small-en-v1.5; hybrid-rerank: BAAI/bge-small-en-v1.5, rerank Xenova/ms-marco-MiniLM-L-6-v2 | [20261203T185719Z_nfcorpus](20261203T185719Z_nfcorpus/summary.md) |
| arguana | arguana | test | matches (arguana) | bm25: BAAI/bge-small-en-v1.5; dense: BAAI/bge-small-en-v1.5; hybrid: BAAI/bge-small-en-v1.5; hybrid-rerank: BAAI/bge-small-en-v1.5, rerank Xenova/ms-marco-MiniLM-L-6-v2 | [20261203T191403Z_arguana](20261203T191403Z_arguana/summary.md) |
| scidocs | scidocs | test | matches (scidocs) | bm25: BAAI/bge-small-en-v1.5; dense: BAAI/bge-small-en-v1.5; hybrid: BAAI/bge-small-en-v1.5; hybrid-rerank: BAAI/bge-small-en-v1.5, rerank Xenova/ms-marco-MiniLM-L-6-v2 | [20261203T201433Z_scidocs](20261203T201433Z_scidocs/summary.md) |
| miracl-sw | miracl-sw | dev | matches (miracl-sw) | bm25: minishlab/potion-multilingual-128M; dense: minishlab/potion-multilingual-128M; hybrid: minishlab/potion-multilingual-128M | [20261203T212241Z_miracl-sw](20261203T212241Z_miracl-sw/summary.md) |
| miracl-yo | miracl-yo | dev | matches (miracl-yo) | bm25: minishlab/potion-multilingual-128M; dense: minishlab/potion-multilingual-128M; hybrid: minishlab/potion-multilingual-128M | [20261203T213742Z_miracl-yo](20261203T213742Z_miracl-yo/summary.md) |

Each benchmark's own summary has the full metric table, latency and indexing figures. See `suite.json` and each `manifest.json` for exact settings, versions and fingerprints.
