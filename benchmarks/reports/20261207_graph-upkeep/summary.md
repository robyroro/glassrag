# Entity graph upkeep: writes without rebuilds

`scripts/bench_graph.py` on 2026-12-07 (Windows 11, Python 3.14.3, 12 logical CPUs), code at
`4c2dd30` (HotpotQA from a worktree at that commit; MuSiQue from the same code before it was
committed). One document per passage, hashing embeddings, sparse retrieval, `top_k` 10, graph
expansion with its defaults.

    python scripts/bench_graph.py benchmarks/datasets/musique --split dev --json musique.json
    python scripts/bench_graph.py benchmarks/datasets/hotpotqa --split dev --json hotpotqa.json

| | MuSiQue | HotpotQA |
|---|---:|---:|
| chunks / entities | 21,523 / 109,401 | 68,257 / 341,869 |
| first build (the first query waits) | 5.8 s | 25.3 s |
| graph memory (traced, v0.7.0 → now) | 31 → 62 MiB | 102 → 198 MiB |
| query p50 without / with graph expansion | 41.5 / 44.0 ms | 96.1 / 99.8 ms |
| graph stage p50 / p95 | 2.2 / 3.0 ms | 3.8 / 6.1 ms |
| 200 writes (150 ingestions, 50 deletions): builds | **0** | **0** |
| graph stage after each write, p50 / p95 / max | 2.9 / 4.4 / 8.6 ms | 5.1 / 8.9 / 13.0 ms |
| queries identical to a freshly built graph (hits and scores) | 300 / 300 | 300 / 300 |
| query after a write by another process | 156 ms, stale | 345 ms, stale |
| background rebuild after it | 6.6 s | 25.3 s |

Before this change every query that followed a write waited for a full rebuild (the first build
column), and so did the query after a write by another process. Now only the first query of a
collection waits (the API builds graphs in the background on start when graph expansion is on).
The query after a foreign write is slower than usual because the rebuild thread competes for the
interpreter lock; it does not wait for the rebuild.

Memory: the graph keeps each chunk's name spans so that updates stay exact, about twice the
v0.7.0 graph. The memory row comes from building both graphs from the corpus files under
`tracemalloc` (the `graph_traced_mb` field of the JSON files undercounts: its graph shares the
interned keys of the live one). During a background rebuild the old and the new graph coexist.

Raw results: `musique.json`, `hotpotqa.json`.
