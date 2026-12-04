# pgvector vector store — plan

Spec: `docs/superpowers/specs/2026-12-04-pgvector-store-design.md`.

1. Config: `vector_store.provider = "pgvector"`, `dsn_env`, `schema_name`, `index`, `hnsw_m`,
   `hnsw_ef_construction`, `hnsw_ef_search`, `connect_timeout_s`.
2. `storage/pgvector.py`: `PgVectorStore` (extension and version check, registry, per-collection
   tables, upsert, delete, `set_payload`, filtered search, count); factory and doctor.
3. Vector store contract test over memory, embedded Qdrant and pgvector (`hnsw`, `exact`);
   recall and selective-filter tests; `RAG_ENGINE_TEST_VECTORS=pgvector` in the test helpers.
4. CI: the PostgreSQL job on `pgvector/pgvector:pg17` with both PostgreSQL stores.
5. Docs: configuration reference and a "Vectors in PostgreSQL" section, deployment (shared
   deployments, backups), threat model, README, CHANGELOG; ROADMAP v0.5.0 section.
