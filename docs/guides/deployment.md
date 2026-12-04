# Deployment

## Local (single process)

`rag-engine serve` with the defaults is the simplest deployment: SQLite and embedded Qdrant under
`data_dir`, models in `data_dir/models`, the API on `127.0.0.1:8000`. Embedded Qdrant allows only
one process to open its directory, so stop the server before using the CLI on the same data, or
use a Qdrant server.

## Docker Compose

```bash
docker compose up --build --wait             # API + Qdrant server
scripts/compose_smoke.sh                     # optional end-to-end check (also run in CI)
```

To generate answers with the Ollama container, uncomment the four `RAG_ENGINE_GENERATION__*`
variables of the `api` service in `docker-compose.yml`, then:

```bash
docker compose --profile ollama up --build --wait
docker compose exec ollama ollama pull qwen2.5:3b
```

`RAG_ENGINE_GENERATION__LOCAL_HOSTS: '["ollama"]'` tells the engine that the `ollama` service runs
on this machine. Without it the engine refuses the provider, because a host name that is not
loopback is treated as remote (see `generation.allow_remote`). To use an Ollama server running on
the Docker host instead, set the base URL to `http://host.docker.internal:11434` and list
`host.docker.internal`.

- Host ports are bound to `127.0.0.1`. The API listens on `0.0.0.0` inside its container, which
  the engine only allows because compose sets `RAG_ENGINE_API__ALLOW_UNAUTHENTICATED_REMOTE=true`.
  Configure `api.api_keys` and remove that variable before exposing the port elsewhere.
- Volumes: `rag-data` (SQLite, ingestion jobs), `rag-models` (model cache), `qdrant-data`,
  `ollama-data`.
- The image runs as an unprivileged user (uid 10001) and has a health check on
  `/api/v1/health`. Qdrant telemetry is disabled.
- The first ingestion downloads the embedding model into `rag-models` (about 70 MB for the
  default model).

**Upgrading from a version before 2026-11-30**: older images did not create `/models`, so Docker
created the `rag-models` volume owned by root and model downloads failed with "could not load
model". Remove that volume once (`docker compose down`, then `docker volume rm <project>_rag-models`,
which holds only the re-downloadable model cache) and start again.

## Production considerations

This is pre-alpha software. Before using it with sensitive data:

- enable API keys with collection scopes, and terminate TLS in a reverse proxy;
- keep `ingestion.isolation = "process"` (the default) and run ingestion of untrusted files in a
  container: the parser worker has time and memory limits but no file system or network
  confinement;
- use a Qdrant server with its own authentication and backups;
- keep `generation.allow_remote = false` unless sending document text to that provider is
  acceptable;
- monitor `/api/v1/health/ready` and `/api/v1/metrics`, or export traces and metrics to your
  OpenTelemetry collector (`[telemetry]`, see the configuration guide).

Several API processes or hosts can share one deployment when the metadata store is PostgreSQL
(`[metadata_store] provider = "postgres"`, see the configuration guide) and vectors live in a
Qdrant server or in the same PostgreSQL database (`[vector_store] provider = "pgvector"`);
multiple workers sharing one SQLite file are not supported. Background work
(ingestion jobs and evaluation runs) runs in the process that accepted the request, and an
evaluation run interrupted by a restart is recovered by the next process that starts.

## Backup and restore

State lives in two places that must be backed up together:

1. **Metadata and lexical index**: `<data_dir>/metadata.sqlite3`. Use SQLite's online backup,
   which is safe while the server runs:

   ```bash
   sqlite3 .rag-engine/metadata.sqlite3 ".backup 'backup/metadata.sqlite3'"
   ```

   With the PostgreSQL store, dump its schema instead:
   `pg_dump --schema=rag_engine --format=custom "$RAG_ENGINE_POSTGRES_DSN" > metadata.dump`.

2. **Vectors**: for embedded Qdrant, stop the process and copy `<data_dir>/qdrant/`. For a Qdrant
   server, use its snapshot API (`POST /collections/{name}/snapshots`). With pgvector, dump both
   schemas in one consistent snapshot:
   `pg_dump --schema=rag_engine --schema=rag_engine_vectors --format=custom "$RAG_ENGINE_POSTGRES_DSN" > rag.dump`.

Restore both from the same point in time. If they diverge, `rag-engine collections verify <name>`
reports the mismatch; vectors without chunk rows are ignored by retrieval, and missing vectors can
be recreated by re-ingesting the affected documents (re-ingestion of changed content creates a new
version; unchanged content is skipped, so delete and re-ingest documents whose vectors are lost).

The model cache can be re-downloaded and does not need a backup.
