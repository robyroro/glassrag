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
