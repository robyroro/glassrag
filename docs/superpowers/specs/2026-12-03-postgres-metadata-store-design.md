# PostgreSQL metadata store — design

Date: 2026-12-03. Status: decided (sixth v0.3.0 item). Roadmap line: "PostgreSQL metadata store for
multi-process deployments".

## Question

The metadata store (collections, documents, chunk text and metadata, BM25 postings, ingestion
jobs, evaluations) is one SQLite file that one process owns (ADR 0002). Deployments that run
several API processes or hosts behind a load balancer cannot share it. ADR 0002 asked for a storage
interface narrow enough to add PostgreSQL later; this is that implementation.

## Decisions

### Same contract, same results

`PostgresStore` implements every public method of `SQLiteStore` with the same signature and
returns the same values for the same data. The type the engine, retrievers, evaluator and doctor
accept is `MetadataStore = SQLiteStore | PostgresStore` (`storage/metadata.py`): a union rather than
a protocol, so mypy checks every call against both implementations. The equivalence is tested
directly: `tests/unit/test_postgres_store.py` runs the same calls on both stores and compares the
results, including the lexical snapshot arrays; and with `RAG_ENGINE_TEST_STORE=postgres` the
whole test suite runs with PostgreSQL behind every test engine (a CI job does this against a
PostgreSQL 17 service container).

Details that keep the results equal:

- Text keys and terms use `COLLATE "C"`, so `ORDER BY` is byte order, as in SQLite and Python. The
  lexical snapshot depends on chunk IDs and terms sorted the same way as the in-memory index.
- Insertion order (SQLite's `rowid`, the tie-breaker of evaluation listings) is an identity column
  `seq` on `eval_sets` and `eval_runs`.
- JSON payloads and timestamps are stored as the same text the SQLite store writes; only
  `chunks.user_metadata` is `jsonb`, because metadata filters compare its values.
- Document search uses `ILIKE` with the same escaping as SQLite's `LIKE`.

One deliberate difference: a filter value `true` matches only the JSON value `true`. SQLite's
`json_extract` turns `true` into 1, so there it also matches the number 1. PostgreSQL's behavior is
the one the vector store filters already have, and emulating SQLite's would need a cast on every
filter.

### Writers serialized across processes

SQLite runs write transactions one at a time (`BEGIN IMMEDIATE`). Under PostgreSQL's default
isolation two processes replacing the same document could both delete it and then both insert it,
and one would fail on the primary key. Every write transaction therefore takes one
transaction-scoped advisory lock first. Ingestion throughput is bounded by single-writer commits,
as it is with SQLite. Reads take no lock.

The lexical snapshot (revision, chunk lengths and all postings) is read in one `REPEATABLE READ
READ ONLY` transaction, so the three parts are consistent without blocking writers. Postings are
aggregated per term in SQL (`string_agg` of chunk IDs and frequencies, ordered by chunk ID) and
streamed through a server-side cursor. Every process keeps its own in-memory BM25 index and
rebuilds it when the collection revision changes, which already handles writes made by other
processes.

Bulk inserts of chunks and postings use `COPY`.

### Evaluation runs owned by a process

At startup the API marks runs left `queued` or `running` as interrupted. With a shared store that
would also interrupt runs another live process is executing. A process now owns each run it
creates through a session-level advisory lock keyed by the run ID, taken before the run row
becomes visible and released when the run finishes. Recovery claims a run with
`pg_try_advisory_lock` and skips it if the lock is held. The lock ends with the owner's connection,
so a crashed process's runs are recovered by the next process that starts. `SQLiteStore` always
grants the claim, since one process owns an SQLite file.

### Configuration and packaging

```toml
[metadata_store]
provider = "postgres"          # default "sqlite"
dsn_env = "RAG_ENGINE_POSTGRES_DSN"
schema_name = "rag_engine"
connect_timeout_s = 10
```

The connection string comes only from the environment variable named by `dsn_env`, like the other
secrets. The tables live in `schema_name`, created if missing; migrations are numbered like
SQLite's and applied under a session advisory lock, so processes starting together do not race.
The driver is psycopg 3 (`postgres` extra, `psycopg[binary]`, LGPL-3.0), imported only when the
PostgreSQL store is selected. It is not part of `all` or the Docker image. PostgreSQL 14 or later
is required (the oldest release still supported upstream).

One connection per process, guarded by a lock as the SQLite connection is. The store's lock already
serializes access within a process, and a pool would only help once reads are no longer
serialized, which would also change the SQLite store.

## Out of scope

- Migrating an existing SQLite store into PostgreSQL. Re-ingesting the documents builds the same
  state.
- Running ingestion jobs on a process other than the one that accepted them (a job queue).
- Connection pooling and read replicas.
- Moving vectors into PostgreSQL (pgvector). Qdrant stays the vector store.

## Acceptance

- The contract tests pass against both stores, and the full suite passes with
  `RAG_ENGINE_TEST_STORE=postgres`.
- Concurrency tests: two connections replacing the same document from two threads complete with
  no conflict, the revision counts every write, and startup recovery leaves a live process's run
  alone but recovers it once the owner's connection closes.
- `rag-engine doctor` reports the store in use; a missing connection string or an unreachable
  server is a configuration error.
- Configuration, deployment and licensing guides, CHANGELOG.
