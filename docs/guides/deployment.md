# Deployment

## Local (single process)

`rag-engine serve` with the defaults is the simplest deployment: SQLite and embedded Qdrant under
`data_dir`, models in `data_dir/models`, the API on `127.0.0.1:8000`. Embedded Qdrant allows only
one process to open its directory, so stop the server before using the CLI on the same data, or
use a Qdrant server.

## Docker Compose

```bash
docker compose up --build                    # API + Qdrant server
docker compose --profile ollama up --build   # also an Ollama container
docker compose exec ollama ollama pull qwen2.5:3b
```

- Host ports are bound to `127.0.0.1`. The API listens on `0.0.0.0` inside its container, which
  the engine only allows because compose sets `RAG_ENGINE_API__ALLOW_UNAUTHENTICATED_REMOTE=true`.
  Configure `api.api_keys` and remove that variable before exposing the port elsewhere.
- Volumes: `rag-data` (SQLite, ingestion jobs), `rag-models` (model cache), `qdrant-data`,
  `ollama-data`.
- The image runs as an unprivileged user and has a health check on `/api/v1/health`.

These files are built in CI but have not yet been exercised end to end against a running Docker
daemon; treat them as a starting point.

## Production considerations

This is pre-alpha software. Before using it with sensitive data:

- enable API keys with collection scopes, and terminate TLS in a reverse proxy;
- run ingestion of untrusted files in a resource-limited container (parsers are not sandboxed);
- use a Qdrant server with its own authentication and backups;
- keep `generation.allow_remote = false` unless sending document text to that provider is
  acceptable;
- monitor `/api/v1/health/ready` and `/api/v1/metrics`.

There is no Kubernetes or multi-node support, and multiple API workers sharing one SQLite file
are not supported.

## Backup and restore

State lives in two places that must be backed up together:

1. **Metadata and lexical index**: `<data_dir>/metadata.sqlite3`. Use SQLite's online backup,
   which is safe while the server runs:

   ```bash
   sqlite3 .rag-engine/metadata.sqlite3 ".backup 'backup/metadata.sqlite3'"
   ```

2. **Vectors**: for embedded Qdrant, stop the process and copy `<data_dir>/qdrant/`. For a Qdrant
   server, use its snapshot API (`POST /collections/{name}/snapshots`).

Restore both from the same point in time. If they diverge, `rag-engine collections verify <name>`
reports the mismatch; vectors without chunk rows are ignored by retrieval, and missing vectors can
be recreated by re-ingesting the affected documents (re-ingestion of changed content creates a new
version; unchanged content is skipped, so delete and re-ingest documents whose vectors are lost).

The model cache can be re-downloaded and does not need a backup.
