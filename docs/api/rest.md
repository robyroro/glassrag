# REST API

Start the server with `rag-engine serve` (default `127.0.0.1:8000`). Interactive OpenAPI
documentation is served at `/docs` and the schema at `/openapi.json`. All endpoints are under
`/api/v1`.

## Conventions

- **Errors** always use one envelope; stack traces are never returned:

  ```json
  {"error": {"code": "collection_not_found", "message": "Collection 'x' does not exist.",
             "request_id": "4f0c..."}}
  ```

  | Status | Codes |
  |---|---|
  | 400 | `invalid_input` |
  | 401 | `unauthorized` |
  | 403 | `forbidden` |
  | 404 | `not_found`, `collection_not_found`, `document_not_found` |
  | 409 | `conflict` |
  | 413 | `payload_too_large` |
  | 415 | `unsupported_format` |
  | 422 | `invalid_request` (schema validation, with `details`), `document_rejected`, `empty_document` |
  | 429 | `rate_limited` |
  | 502 / 504 | provider failures (`embedding_error`, `generation_error`, ...) / provider timeout |
  | 503 | `configuration_error` (for example, no generation provider configured) |

- **Request IDs**: send `X-Request-ID` (1–64 characters of `A-Za-z0-9._-`) or one is generated;
  it is echoed in the response header and in error bodies.
- **Pagination**: `limit` and `offset` query parameters; responses contain `next_offset`
  (`null` on the last page).
- **Authentication**: disabled when no keys are configured. With keys, send
  `Authorization: Bearer <key>` or `X-API-Key: <key>`. Keys are configured as SHA-256 hashes and
  may be limited to collections:

  ```toml
  [[api.api_keys]]
  name = "reader"
  sha256 = "<hex sha256 of the key>"   # python -c "import hashlib;print(hashlib.sha256(b'KEY').hexdigest())"
  collections = ["handbook"]           # omit for all collections
  ```

  Liveness (`/health`) and readiness (`/health/ready`) do not require a key.
- **Rate limiting**: `api.rate_limit_per_minute` (0 disables it), per API key or client address.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/health/ready` | Metadata and vector store availability (503 when unavailable) |
| GET | `/models` | Configured embedding, reranking and generation models |
| GET | `/metrics` | In-process request counts and latency percentiles per route |
| GET | `/collections` | List collections visible to the caller |
| POST | `/collections` | Create a collection `{"name": "..."}` |
| GET | `/collections/{name}` | Collection details and counts |
| DELETE | `/collections/{name}` | Delete a collection and all indexed data |
| GET | `/collections/{name}/documents` | List documents |
| GET | `/collections/{name}/documents/{id}` | Document details |
| GET | `/collections/{name}/documents/{id}/chunks` | Chunks with provenance |
| DELETE | `/collections/{name}/documents/{id}` | Delete a document and its chunks |
| POST | `/ingestion` | Upload documents (multipart); `?wait=true` to ingest synchronously |
| GET | `/ingestion/{job_id}` | Ingestion progress and per-file results |
| POST | `/retrieval` | Ranked evidence with a per-stage trace |
| POST | `/query` | Grounded answer with citations; `"stream": true` for server-sent events |

The web console is served at `/ui/` when it is built into the package (`api.ui_enabled`,
default `true`). Its pages load without an API key and send a strict Content-Security-Policy;
the console then calls the endpoints above with the key the user enters.

There is no evaluation endpoint yet; run evaluations with `rag-engine benchmark run`.

## Examples

```bash
curl -s -X POST localhost:8000/api/v1/collections -H 'Content-Type: application/json' \
  -d '{"name": "handbook"}'

curl -s -X POST 'localhost:8000/api/v1/ingestion?wait=true' \
  -F collection=handbook -F 'metadata={"team": "platform"}' \
  -F files=@examples/sample-docs/networking.md -F files=@examples/sample-docs/http-methods.csv

curl -s -X POST localhost:8000/api/v1/retrieval -H 'Content-Type: application/json' \
  -d '{"query": "What does ECONNRESET mean?", "collection": "handbook", "top_k": 3,
       "filters": {"team": "platform"}}'

curl -s -N -X POST localhost:8000/api/v1/query -H 'Content-Type: application/json' \
  -d '{"question": "Is PUT idempotent?", "collection": "handbook", "stream": true}'
```

A retrieval response contains `hits` (each with `rank`, `score`, `score_kind`, `stage_scores`
and the chunk with its `metadata.location`) and a `trace` with `processed_query`, `mode`,
`stages[]` (`name`, `latency_ms`, `score_kind`, `candidates[]`) and `warnings`.

A query response contains `status` (`answered`, `unsupported`, `abstained`), `text`,
`citations[]` (document, chunk, location, excerpt, retrieval rank/score and `lexical_support`),
`invalid_citation_markers`, the full `retrieval` result, the assembled `context` (including
dropped candidates and reasons) and `generation` (provider, model, token usage, latency).

The SSE stream emits `retrieval`, `context`, any number of `delta` events with text, and a final
`answer` (or `error`) event whose data is the same JSON as the non-streaming response.

## Security notes

Document text, excerpts and answers are returned exactly as stored or generated and may contain
markup. Render them as text. Keep the server on loopback or behind authentication; see
[the threat model](../architecture/threat-model.md).
