# ADR 0002: SQLite as source of truth, with an in-house BM25 index

- Status: accepted
- Date: 2026-11-29

## Context

The engine needs document/chunk metadata, a lexical index and a vector index that stay consistent
under partial failures, work locally without services, and isolate collections. PostgreSQL was the
preferred metadata store in the initial plan; SQLite FTS5 and external search engines were options
for lexical search.

## Decision

- Store collections, documents, chunks, lexical postings and ingestion jobs in SQLite (WAL mode,
  versioned migrations via `PRAGMA user_version`). SQLite is the source of truth.
- Implement BM25 over an explicit `postings(collection, term, chunk_id, tf)` table rather than
  FTS5, so tokenization (identifier splitting, CJK bigrams, optional stopwords) and scoring are
  under our control, inspectable and identical across platforms.
- Vector stores hold vectors and filterable payload only. Writes go vectors → SQLite transaction →
  delete stale vectors; reads drop candidates without a chunk row.
- Keep a storage interface narrow enough that a PostgreSQL implementation can be added for
  multi-process deployments.

## Consequences

- Zero external services for local use; trivial backups; exact, deterministic BM25 scores.
- Partial failures leave orphan vectors at worst, which are invisible to results and detectable
  with `collections verify`.
- Collection statistics are computed with SQL per query. This is fine for small and medium
  collections and has not been measured at large scale; caching statistics or moving to
  PostgreSQL/a dedicated index will be needed later.
- A single SQLite connection serialized by a lock limits write concurrency to one process.

## Update (2026-11-30): in-memory BM25 index kept current with deltas

Per-query SQL aggregation took 183 ms at 7.6k chunks and about 3 s at 99k chunks. The decision
above stands (SQLite is the source of truth, scoring is ours); the query path changes:

- `BM25Retriever` keeps one in-memory `BM25Index` per collection: postings in compressed sparse
  rows by term (NumPy arrays), built once from a consistent SQLite snapshot. Queries cost a few
  vectorized operations per query term (about 5 ms p50 at 99k chunks).
- Schema v2 adds `collection_revisions`, bumped by every write that changes chunks or postings.
  Each query compares the cached index's revision with SQLite's (one indexed lookup).
- Writes made through the engine are applied to the cached index as deltas instead of triggering
  a rebuild (a full rebuild took 17 s at 99k chunks). The engine wraps each document write in
  `BM25Retriever.writing()`, which holds the retriever lock across the SQLite transaction and the
  delta, so a query can never see the new revision before the delta lands. A delta is applied
  only if the revision advanced by exactly one; otherwise another process wrote in between and
  the next query rebuilds from SQLite.
- Removed chunks are tombstoned; added chunks go to small segments that are merged
  geometrically, and the whole index is compacted once deltas or tombstones reach 25% of it.
  Collection statistics are maintained exactly and document frequencies are counted over live
  postings, so scores equal a fresh build's.
- Scores are summed over query terms in sorted order. Floating-point addition is not associative;
  a fixed order keeps theoretically equal scores bitwise equal, so ties are broken by chunk ID as
  documented. Before this change, permuting query terms could reorder tied results.

Consequences:

- Writes by other processes still cost a full rebuild on the next query, as does the first query
  after start-up. The snapshot is read one row per term (chunk IDs and term frequencies
  concatenated by SQLite) straight into NumPy arrays, so no per-posting Python objects are kept:
  on SciFact ×13 (10.2M postings) the build takes 13.1 s and the process peaks at 518 MB (before:
  17.6 s and 3.7 GB). Persisting the arrays across restarts remains a possible follow-up.
- Memory is about 12 bytes per posting plus chunk-ID and vocabulary strings (118 MB of arrays at
  10.2M postings).
- Correctness is tested by comparing every result with BM25 computed directly in SQL, bitwise,
  after random ingestion, replacement, deletion, filters, concurrent writes and foreign writes.
