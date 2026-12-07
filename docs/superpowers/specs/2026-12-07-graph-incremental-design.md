# Graph updates without rebuilds, then graph expansion on by default (design)

Date: 2026-12-07. Roadmap item: v0.8.0, "Graph updates that do not block the first query after
a write (incremental or in the background), then graph expansion on by default".

## Problem

The entity graph (`rag_engine.retrieval.graph`) is cached per collection and keyed by the
collection's revision. Any write bumps the revision, so the first graph query after a write
rebuilds the whole graph: about 5.8 s on MuSiQue (21.5k chunks) and 13 s on HotpotQA (66.6k).
On a collection that is being written, a default-on graph would add that wait to queries over
and over. The placement report (2026-12-06) qualified graph expansion to be on by default and
left the switch waiting for this.

## Design

### Exact incremental updates

A chunk's links depend on other chunks in one way: a shorter span of a name run ("Tom Hanks"
inside "Oscar Winner Tom Hanks") is a mention only while some chunk is *about* that name. A new
page can therefore add mentions to old chunks, and deleting the last page about a name removes
them. To update exactly, each chunk keeps its entity keys in three parts:

- `about`: keys of its document title;
- `runs`: keys of its name runs, always mentions (unless the chunk is about them);
- `spans`: keys of shorter spans that are not runs, mentions while known.

`entities.mention_candidates(text)` returns runs and spans, and `mention_keys(text, known)` is
now `runs | (spans & known)`, so the rule is stated once. The graph keeps three indexes from key
to chunks (`about`, `mentions`, `spans`). Adding chunks registers their about keys; a key that
gets its first page becomes a mention of every older chunk listed under it in `spans`. Removing
chunks reads their mentions first (before the known keys change), then unlinks; a key that loses
its last page stops being a mention of the chunks in `spans`. A chunk's mentions are computed on
demand (`runs` plus known `spans`, minus `about`), not stored.

`neighbours` sums link weights per seed in sorted key order, as before, and computes the IDF from
the live counts, so after any sequence of adds and removes the scores are bitwise equal to those
of the v0.7.0 graph built from the chunks left. The tests keep the v0.7.0 build as an oracle and
compare every seed after every random operation.

Memory: most keys link one chunk, so an index entry holds a plain string until it has two chunks,
then a set; chunk keys are interned tuples. The extra `spans` index still roughly doubles the
graph's memory (MuSiQue: 31 → 62 MiB traced; HotpotQA: 102 → 198 MiB). Entity and link counts
are kept as counters, since recounting them after every write cost milliseconds per query.

### Keeping the cache current

`GraphIndexCache` keeps one graph per collection and has two locks: `_write_lock` (one engine
write at a time; also taken when a build starts and when it is installed) and `_lock` (the graphs
and their contents, held only for in-memory work). Lock order: `_write_lock`, then `_lock`.

- **Engine writes.** `RAGEngine._index_writing` wraps each metadata-store write in both the BM25
  and the graph writer and records the stored chunks (ID, title, text) and the removed IDs. The
  graph writer reads the revision before and after: a bump of exactly one on a current graph is
  applied and the graph stays current; any other bump (another process wrote meanwhile) is still
  applied but marks the graph stale. Entity keys are extracted before taking `_lock`. When no
  graph or build exists for the collection, a write costs one revision read.
- **First query.** It starts a build in a background thread and waits for it (`build_ms` in the
  trace, as before). Concurrent queries wait for the same build.
- **Stale graph** (another process wrote). The query starts a rebuild and is answered from the
  previous graph, reported as `stale` in the trace. Neighbours are still filtered by the current
  filters and access groups, and deleted chunks are dropped when the placed chunks are read, so a
  stale graph can miss links but cannot return what a caller may not see.
- **Writes during a build.** A build reads the revision when it starts (under `_write_lock`, so
  no engine write is in flight) and the engine writes made while it reads are queued on it. When
  it finishes it replays them (adds and removes are idempotent, so a write the read already saw
  does no harm), and it is current only if the store's revision equals the start revision plus
  the queued bumps; otherwise it is installed as stale and the next query rebuilds.
- **Warm-up.** `RAGEngine.warm_graphs()` builds every collection's graph, one after another, in a
  background thread when `retrieval.graph.enabled` is on; the API calls it at start-up.
- **Eviction** (collection deleted) drops the graph and forgets a running build, whose result is
  then discarded.

Python threads share the GIL, so a background rebuild slows concurrent queries somewhat; it does
not make them wait for the rebuild.

## Measurement

`scripts/bench_graph.py` (hashing embeddings, sparse retrieval, one passage per document): first
build, traced memory, graph stage latency, 200 one-document writes (a quarter of them deletions)
each followed by a graph query, the number of builds during them, identical hits and scores
against a graph built from scratch, and a write by another process. Runs on MuSiQue and HotpotQA.

## Graph expansion on by default: the rank-5 placement

The placement report measured `first_rank` 6 with 30 hits per query. With the engine's default
`top_k` of 5 the placed chunk takes rank 5 instead, which was not measured. Four configs
(`benchmarks/configurations/graph/*-default.toml`) measure exactly the default: each variant
returns `top_k` 5 (`evidence_returned`), without graph expansion and with its defaults; same
samples and index settings as the placement reports.

**Decision rule** (fixed before the runs). Graph expansion becomes on by default if, against no
graph expansion at `top_k` 5, it raises complete@5 on MuSiQue and HotpotQA with p < 0.05, lowers
no hop count or question type by more than a point, and lowers nDCG@5 and Recall@5 on SciFact and
NFCorpus test by at most 0.3 points each with no significant drop (p >= 0.05). Otherwise it stays
off and the result is documented; the non-blocking updates land either way.

**Outcome** (2026-12-07). Complete@5 rose on MuSiQue (+4.2 points) and HotpotQA (+9.8), both
p < 0.001, and SciFact was unchanged, but NFCorpus nDCG@5 fell by 0.67 points (p = 0.019) and
HotpotQA comparison questions lost 1.9 points of complete@5. The rule failed on two counts, so
graph expansion stays off by default; see the experiment log.

Benchmark configs whose baselines meant "no graph expansion" now pin
`retrieval.graph.enabled = false`, so they keep measuring the same thing whatever the default.
