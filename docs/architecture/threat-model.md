# Threat model

Scope: rag-engine 0.9.0 as a library, CLI and API server (one process, or several sharing a
PostgreSQL metadata store and a Qdrant server or pgvector). This document lists the assets,
trust boundaries and threats we design against, what is implemented, and what is not.

## Assets

- Document content and metadata in collections.
- Credentials: provider API keys and the PostgreSQL connection string (environment variables),
  API keys for the server (stored as SHA-256 hashes in configuration).
- Availability of the API process and the host's CPU, memory and disk.

## Trust boundaries

| Input | Trust | Notes |
|---|---|---|
| Configuration files and environment | Trusted (operator) | Decide providers, endpoints and limits. |
| Uploaded or ingested files | Untrusted | Parsed in-process. |
| Retrieved text placed in prompts | Untrusted | May contain adversarial instructions. |
| Queries and API request bodies | Untrusted | Validated by Pydantic schemas. |
| Model output | Untrusted | Rendered as text; citations validated. |
| Model weights from the Hugging Face Hub | Trusted publisher, verified by the hub client | Downloaded on first use (embedding, reranking and, when enabled, entailment models); `grounding.revision` pins the entailment model's files. With `embedding.pooling`, the ONNX export of the repository named in `embedding.model` is loaded as weights only (no repository code runs). |
| PostgreSQL metadata store and pgvector | Trusted (operator) | Shared by every process; whoever can write to their schemas controls what every process retrieves. |
| Benchmark datasets | Verified by pinned SHA-256 | Downloaded only by the benchmark tooling, never at query time. |

## Threats and mitigations

### Malicious or malformed files

- Content-based format detection; extension/content mismatches rejected; binaries, executables
  and non-DOCX ZIP archives rejected.
- Limits on file size, pages, extracted characters, CSV rows, JSON depth, ZIP entries, total
  uncompressed size and compression ratio (zip bombs). Limits are configurable under
  `[ingestion]`.
- One failing document never aborts a batch; unexpected parser exceptions are converted into a
  failed item.
- python-docx parses XML with entity resolution disabled; HTML parsing uses the standard library
  parser and drops script, style, template, iframe and object content.
- Parsers run in a separate worker process by default (`ingestion.isolation = "process"`,
  [ADR 0004](../adr/0004-parser-sandbox.md)): a wall-clock limit per document
  (`parse_timeout_s`), a memory limit applied by the worker before it reads input
  (`parse_memory_mb`; `RLIMIT_AS` on POSIX, a Job Object on Windows), crash containment, a
  minimal environment without credentials, and JSON-only replies with a size cap.
- **Not implemented:** file system and network confinement of the parser worker; macOS does not
  enforce the memory limit. Run ingestion of untrusted files in a container for those layers.

### Path traversal and filesystem exposure

- Upload filenames are reduced to their base name and stripped of control characters; they are
  used as identifiers, never as filesystem paths.
- Directory ingestion does not follow symbolic links and skips hidden files and directories.
- Collection names are restricted to `[a-z0-9][a-z0-9_-]{0,62}`.

### Prompt injection through retrieved documents

- Sources are wrapped in delimited blocks; delimiter look-alikes in content are neutralized.
- The system prompt states that sources are data; the model has no tools and cannot trigger
  actions.
- Citations are validated against the provided context, so a model cannot introduce sources.
- **Residual risk:** a model may still follow injected instructions in its *text*. The prompt is
  not a security boundary. Applications must not execute or auto-act on model output and must
  render it as plain text.
- Multi-step retrieval (opt-in) shows retrieved passages to the model, which writes the next
  search query. An injected instruction can steer that query, but the query only runs against
  the same collection with the request's filters and access groups, and is at most 200
  characters; the worst case is a wasted round or less relevant hits, never another
  collection's or a hidden document's text.
- Graph expansion (on by default) adds chunks that share names with the top hits. Text in a document can
  steer which chunks are linked (by naming other entities), but neighbours come only from the
  same collection and are checked against the request's filters and access groups in the
  metadata store, so a crafted document can only change the order of visible hits. The graph
  holds every chunk's entity keys in memory (no chunk text). Any caller can ask for it per
  request (`graph: true`) even when the server default is off, and it is not charged against the
  query quota: the first such request builds the collection's graph (seconds per 100k chunks,
  about 3 KB of memory per chunk); writes through the engine update it in place, and a write
  by another process makes the next request start a background rebuild while it is answered from
  the previous graph, so callers cannot make requests wait for rebuilds.
- The answerability check (opt-in) asks the model, with the same sources as the answer, whether
  they state the answer. An injected instruction can make it reply NO, so the query abstains, or
  YES, so it answers as it would without the check; it adds no capability beyond the answer
  prompt.

### Cross-collection leakage and unauthorized access

- Every metadata store query (SQLite or PostgreSQL) that reads documents, chunks or postings is
  scoped by collection; vector search is per collection (separate Qdrant collections or pgvector
  tables, with table names quoted as identifiers and filter values bound as parameters). Chunk
  hydration only returns chunks belonging to the requested collection. Tests cover each retrieval
  mode.
- API keys can be limited to a list of collections; the check happens server-side on every
  request. Collection listing is filtered by scope.
- Within a collection, API keys can be restricted to access groups. Documents carry their groups
  in the metadata store and in the vector payload of their chunks; both retrievers filter by
  them before ranking, and retrieval then checks every returned chunk's document in the metadata
  store, so a vector payload left stale by an interrupted change cannot widen access. Document
  reads answer 404 for documents the key cannot see; writes apply only to documents it owns;
  routes that read or change the whole collection (creating or deleting it, evaluation) are 403
  for restricted keys. Tests cover each retrieval mode and route.
- **Residual risk:** a restricted key can learn that a source key is taken (re-uploading it fails
  with `forbidden`) and still sees collection-wide counts. Groups are labels in the server
  configuration: there are no users, roles, group hierarchies or deny rules.
- **Not implemented:** identity providers and per-user tokens; multi-tenant isolation beyond
  collections and groups.

### Server-side request forgery

- Provider endpoints are server configuration only; no request field can change a URL.
- HTTP clients do not follow redirects.
- Providers that are not on the local machine are refused unless `generation.allow_remote = true`.
  "Local" means loopback, `*.localhost`, or a host the operator lists in
  `generation.local_hosts` (for example a Compose service). Listing a host does not make any other
  host local.
- The same rule applies to the OpenTelemetry endpoint (`telemetry.allow_remote`,
  `telemetry.local_hosts`), and the standard `OTEL_EXPORTER_OTLP_*` variables cannot redirect it.
  Telemetry is off by default and never carries queries, document text, answers, file names,
  metadata values or exception messages.

### API abuse and resource exhaustion

- Request validation with size limits on queries and parameters; upload size and file-count limits
  (checked while reading).
- Optional token-bucket rate limiting per API key or client address, with a per-key override.
- A request deadline (`api.request_timeout_s`, 300 s by default): a request that has not started
  its response gets 504. A synchronous route's thread cannot be stopped; it finishes in the
  background and still counts against its caller's concurrency limit.
- Optional limits on requests in progress per key or client address.
- Ingestion jobs run on a fixed number of workers behind a bounded queue (jobs and held bytes);
  uploads beyond it are refused before anything is stored.
- Optional daily quotas per key on queries and uploaded bytes, counted atomically in the metadata
  store.
- The server refuses to bind to non-loopback addresses without API keys unless explicitly
  overridden.
- **Not implemented:** distributed rate limiting (the per-minute rate and concurrency are counted
  per process), quotas on retrieval, evaluation runs or tokens.

### Secret exposure

- Secrets are read from environment variables only; configuration output shows variable names.
- Log records pass through a redaction filter for common credential shapes; the engine logs IDs,
  counts and timings, not document text.
- Provider error messages are truncated and never include request headers.
- `.gitignore` excludes `.env` and local data. Up to 0.6.0 every change was also scanned for
  secrets (TruffleHog) in GitHub Actions, which is now turned off.

### Injection into storage

- All SQL uses parameters. Metadata filter keys are validated against a strict pattern before
  they are used in JSON paths; values are always bound parameters. The PostgreSQL schema name
  is always quoted as an identifier.

### Cross-site scripting

- The API returns JSON with `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`.
  Document text, excerpts and answers are returned verbatim and may contain markup; clients
  (including the planned web interface) must render them as text.

### Dependency and supply-chain risk

- Locked dependencies (`uv.lock`); `pip-audit` and the license check (`make audit`,
  `make licenses`) run locally. Up to 0.6.0 they also ran in GitHub Actions (pinned to commit
  SHAs) and Dependabot proposed updates; both are now turned off, so dependency updates are
  manual.

### Telemetry

- The engine sends no telemetry. The Docker image sets `HF_HUB_DISABLE_TELEMETRY=1`; model
  downloads contact the Hugging Face Hub on first use only.

## Deletion

Deleting a document removes its row, chunks, lexical postings and vectors. Deleting a collection
removes all of them plus ingestion job records. Backups and model caches are not touched; see
`docs/guides/deployment.md`.
