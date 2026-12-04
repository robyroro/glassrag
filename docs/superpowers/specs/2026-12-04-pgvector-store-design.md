# pgvector vector store — design

Date: 2026-12-04. Status: decided (first v0.5.0 item). Roadmap line: "Vectors in PostgreSQL
(pgvector)".

## Question

A shared deployment needs two services today: PostgreSQL for the metadata store and a Qdrant
server for vectors, because embedded Qdrant allows one process. Many teams already run
PostgreSQL and would rather not run and back up a second database. Can vectors live in the same
PostgreSQL, with the same results and the same access rules as the other vector stores?

## Decision

A third persistent `VectorStore`, `PgVectorStore` (`[vector_store] provider = "pgvector"`), using
the pgvector extension through psycopg, the driver the PostgreSQL metadata store already uses.
No new dependency: it needs the `postgres` extra. Qdrant stays the default.

### Layout

- A dedicated schema, `vector_store.schema_name` (default `rag_engine_vectors`), so collection
  tables can never collide with the metadata store's tables, even when both use one database.
- One table per collection, named `collection_prefix + collection` (quoted as an identifier):
  `id text primary key`, `document_id text not null`, `access text[] not null default '{}'`,
  `payload jsonb not null` (the whole payload, as the other stores keep it), `embedding
  vector(dimension) not null`, plus a B-tree index on `document_id`.
- A registry table `collection_prefix + "_registry"` (collection, dimension, metric). Collection
  names start with a letter or digit, so no collection table can take that name. A table name
  over PostgreSQL's 63-byte limit is refused when the collection is created.
- Creating and dropping a collection run in one transaction under an advisory lock keyed by the
  table name, so several processes can create the same collection at once.

### Search

- Distance operators by metric: cosine `<=>` (score `1 − distance`), dot `<#>` (score
  `−distance`, the inner product), euclidean `<->` (score = distance, ascending). These are the
  scores the in-memory store and Qdrant return, so `score_kind_for_metric` holds.
- `vector_store.index = "hnsw"` (default) builds an HNSW index with the metric's operator class
  (`m` and `ef_construction` configurable) and sets `hnsw.ef_search` per query; `"exact"` builds
  none, so every search is an exact scan (small collections, or more than 2,000 dimensions,
  which pgvector's HNSW index does not support: refused with a message that names `exact`).
- Filtered searches (metadata filters or access groups) set `hnsw.iterative_scan = strict_order`
  for the query, so a selective filter still returns `limit` results in distance order instead
  of the few that survive the first index scan. This needs pgvector 0.8.0 or later; the store
  checks the installed version at startup when the index is HNSW.
- Filters are SQL with bound values only: `document_id = ANY(...)`; user metadata
  `payload -> 'user' -> key = value::jsonb` (or `= ANY(...)` for lists), which keeps `true`
  distinct from `1` as the other stores do; access `cardinality(access) = 0 OR access && groups`
  (only `cardinality(access) = 0` for a caller without groups). The key is a bound parameter too,
  and keys are validated before they reach any store.

### Connection and extension

- Connection string from the environment variable `vector_store.dsn_env` (default
  `RAG_ENGINE_POSTGRES_DSN`, the metadata store's default, so one variable serves both). Never in
  the configuration file.
- At startup: `CREATE EXTENSION IF NOT EXISTS vector` with the connection's default search path;
  if that is not permitted and the extension is missing, a clear error says to run it as a
  superuser. The search path is then the store's schema plus the extension's schema.
- One autocommit connection per store, serialized by a lock (as `PostgresStore`). Vectors are
  sent as pgvector text literals, so no adapter package is needed; non-finite values are refused.

### Everything else stays the same

The engine, retrievers, access checks after hydration, `collections verify` and the API do not
change: they talk to the `VectorStore` protocol. `rag-engine doctor` reports the schema and the
pgvector version. Backups: `pg_dump` of both schemas, from the same point in time.

## Tests

- A vector store contract test (`tests/unit/test_vector_stores.py`) run against the in-memory
  store, embedded Qdrant and, when a test database with pgvector is available, pgvector with
  `hnsw` and with `exact`: create/exists/drop, upsert and replace, delete, `set_payload`
  (replaces, skips missing IDs), count, metadata filters (scalars, lists, booleans against
  numbers, `document_id`), access groups (public, shared, none), collection isolation, scores
  per metric matching the in-memory store.
- HNSW recall against exact search on 2,000 random vectors (recall@10 ≥ 0.95), and a selective
  filter that must still return `limit` hits.
- `RAG_ENGINE_TEST_VECTORS=pgvector` makes every engine built by the test helpers store vectors
  in pgvector. CI's PostgreSQL job uses the `pgvector/pgvector` image and runs the whole suite
  with both PostgreSQL stores.

pgvector is not installed on the development machine, so the pgvector tests run in CI only.

## Not in scope

Half-precision or binary vectors, IVFFlat, migrating vectors from Qdrant (re-ingest, as for the
metadata store), and a benchmark of pgvector against Qdrant at scale.
