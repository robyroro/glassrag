# PostgreSQL metadata store — plan

Spec: `docs/superpowers/specs/2026-12-03-postgres-metadata-store-design.md`.

1. `storage/postgres.py`: migrations mirroring SQLite's, the connection (schema, search path,
   migration lock), write transactions under an advisory lock, every store method, the lexical
   snapshot from one repeatable-read transaction, metadata filters over `jsonb`.
2. `storage/metadata.py` (`MetadataStore`), `MetadataStoreSettings` (`metadata_store.*`),
   `build_metadata_store`; the engine, retrievers, evaluator and doctor take the union type.
3. Evaluation run ownership: `claim_eval_run` on both stores, the session lock in
   `create_eval_run`, release in `finish_eval_run`, and `LiveEvaluator.recover` skipping runs it
   cannot claim.
4. Tests: helpers (`RAG_ENGINE_TEST_POSTGRES_DSN`, `RAG_ENGINE_TEST_STORE`, a schema per store,
   schemas dropped at session end, `open_second_store`), the contract tests against SQLite,
   concurrency and recovery tests, the configuration errors. Skip the SQLite query-plan tests on
   PostgreSQL.
5. `postgres` extra, `uv.lock`, a CI job with a PostgreSQL service running the whole suite.
6. Docs: configuration (reference and "Shared metadata store"), deployment (multi-process, backup),
   licensing, README, CHANGELOG.
