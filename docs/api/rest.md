# REST API

Start the server with `rag-engine serve` (default `127.0.0.1:8000`). Interactive OpenAPI
documentation is served at `/docs` and the schema at `/openapi.json`. All endpoints are under
`/api/v1`.

From Python, use the client in `rag_engine.client` ([guide](../guides/python-sdk.md)).
From JavaScript or TypeScript, use `sdk/typescript` ([guide](../guides/typescript-sdk.md)).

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
  | 409 | `conflict`, `evaluation_busy` (a run is already in progress on this server) |
  | 413 | `payload_too_large` |
  | 415 | `unsupported_format` |
  | 422 | `invalid_request` (schema validation, with `details`), `eval_set_rejected` (with `details`), `document_rejected`, `empty_document` |
  | 429 | `rate_limited`, `too_many_requests`, `quota_exceeded` (see [Limits and quotas](#limits-and-quotas)) |
  | 502 / 504 | provider failures (`embedding_error`, `generation_error`, ...) / provider timeout, `request_timeout` |
  | 503 | `configuration_error` (for example, no generation provider configured), `ingestion_queue_full` |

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
  groups = ["legal"]                   # omit to see every document; see "Access groups"
  ```

  Liveness (`/health`) and readiness (`/health/ready`) do not require a key.
- **Limits**: a per-minute rate, requests in progress, daily quotas, a request deadline and a
  bounded ingestion queue; see [Limits and quotas](#limits-and-quotas).

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/health/ready` | Metadata and vector store availability (503 when unavailable) |
| GET | `/models` | Configured embedding, reranking and generation models |
| GET | `/metrics` | In-process request counts and latency percentiles per route |
| GET | `/usage` | The caller's limits and today's usage |
| GET | `/collections` | List collections visible to the caller |
| POST | `/collections` | Create a collection `{"name": "..."}` |
| GET | `/collections/{name}` | Collection details and counts |
| DELETE | `/collections/{name}` | Delete a collection and all indexed data |
| GET | `/collections/{name}/documents` | List documents; `q` keeps titles or source keys containing it |
| GET | `/collections/{name}/documents/{id}` | Document details |
| GET | `/collections/{name}/documents/{id}/chunks` | Chunks with provenance |
| PATCH | `/collections/{name}/documents/{id}` | Set and remove metadata keys without re-indexing |
| PATCH | `/collections/{name}/documents` | The same patch on up to 500 documents |
| PUT | `/collections/{name}/documents/{id}/access` | Replace a document's access groups `{"access_groups": [...]}` |
| DELETE | `/collections/{name}/documents/{id}` | Delete a document and its chunks |
| POST | `/collections/{name}/documents/delete` | Delete up to 500 documents |
| POST | `/ingestion` | Upload documents (multipart); `?wait=true` to ingest synchronously |
| GET | `/ingestion/{job_id}` | Ingestion progress and per-file results |
| POST | `/retrieval` | Ranked evidence with a per-stage trace |
| POST | `/query` | Grounded answer with citations; `"stream": true` for server-sent events |
| POST | `/collections/{name}/eval-sets` | Upload an evaluation set (multipart `name`, `description`, `file` as JSONL or CSV) |
| GET | `/collections/{name}/eval-sets` | List sets with their latest run |
| GET | `/collections/{name}/eval-sets/{id}` | A set with its questions |
| DELETE | `/collections/{name}/eval-sets/{id}` | Delete a set and its runs (409 while one runs) |
| POST | `/collections/{name}/eval-sets/{id}/runs` | Start a run (202); one run at a time per server |
| GET | `/collections/{name}/eval-sets/{id}/runs` | Runs of a set, newest first |
| GET | `/collections/{name}/eval-runs/{id}` | Run status, progress, snapshot and aggregates |
| GET | `/collections/{name}/eval-runs/{id}/results` | Per-question results; `sort=<metric>` (weakest first), `filter=errors` |
| POST | `/collections/{name}/eval-runs/{id}/cancel` | Stop a run after the current question |
| DELETE | `/collections/{name}/eval-runs/{id}` | Delete a finished run |
| GET | `/collections/{name}/eval-runs/compare?base=&candidate=` | Compare two finished runs of one set; optional `metric` |

The web console is served at `/ui/` when it is built into the package (`api.ui_enabled`,
default `true`). Its pages load without an API key and send a strict Content-Security-Policy;
the console then calls the endpoints above with the key the user enters.

Evaluation sets and runs are described in [the evaluation guide](../guides/evaluation.md#evaluating-a-live-collection).
`rag-engine benchmark run` remains the tool for comparing methods on public datasets.

### Document metadata and bulk operations

- **Patch.** `{"set": {"team": "security", "reviewed": true}, "remove": ["draft"]}` sets and
  removes keys; other keys stay. `null` is a value that can be set. A key in both lists, a patch
  that changes nothing, an invalid key or the reserved key `document_id` is 400 `invalid_input`.
  Any key may change, including the parser's `extracted_*` keys.
- **Effect.** Lexical, dense and hybrid filters see the new values at once. Nothing is re-parsed
  or re-embedded, `version` stays, `updated_at` changes. Uploading the same content again keeps
  the edited metadata (it is skipped as unchanged); uploading changed content replaces it with the
  upload's metadata.
- **Bulk.** `PATCH .../documents` takes `document_ids` plus `set` and `remove` and returns
  `{"updated": [Document], "missing": [id]}`. `POST .../documents/delete` takes `document_ids` and
  returns `{"deleted": [{"document_id", "chunks_removed"}], "missing": [id]}`. IDs that are not in
  the collection are listed in `missing` rather than failing the request, so repeating it is safe.
  A single-document patch on a missing document is 404 `document_not_found`.
- **Search.** `GET .../documents?q=guide` matches titles and source keys by substring, ignoring
  ASCII case; results stay ordered by source key.

### Access groups

Within a collection, documents can be limited to groups of API keys. A document has
`access_groups` (names of 1–128 characters from `A-Za-z0-9_.:@-`, at most 32); an empty list,
the default and the value of every document indexed before 0.4.0, makes it visible to every key
of the collection. A key with `groups` set is *restricted*: it sees documents with no groups and
documents sharing at least one group with it. It *owns* the documents whose groups are a
non-empty subset of its own. A key without `groups` is unrestricted, as before. The Python
library and the CLI act as unrestricted callers.

| Route | A restricted key |
|---|---|
| `/retrieval`, `/query` (also streamed) | Retrieves only visible documents; the filter runs inside the dense and lexical retrievers, before ranking, so hits, traces, contexts and answers hold nothing else |
| `GET .../documents` | Lists visible documents (filtered in the store, so pages stay full) |
| `GET .../documents/{id}`, `.../chunks` | 404 `document_not_found` for a document it cannot see |
| `PATCH`, `DELETE` and the bulk forms | Change only owned documents; others are 404 (single) or listed in `missing` (bulk) |
| `PUT .../documents/{id}/access` | Owned documents only (404 otherwise); the new groups must be a non-empty subset of the key's (403 `forbidden`) |
| `POST /ingestion` | Form field `access_groups` (a JSON list) must be a non-empty subset of the key's groups (403); without it a new document gets all of the key's groups and a replaced one keeps its groups. A file whose name is the source key of a document the key does not own fails with `forbidden` instead of replacing it; a duplicate of a document it cannot see is indexed as its own copy |
| `POST`/`DELETE /collections`, evaluation routes | 403 `forbidden`: they read or change every document of the collection |

An unrestricted key sets any groups, including `[]`; uploading unchanged content with an
`access_groups` field changes only the groups. Collection details (`document_count`,
`chunk_count`) still count every document.

### Limits and quotas

Server-wide settings under `[api]`:

| Setting | Default | Effect |
|---|---|---|
| `rate_limit_per_minute` | 0 (off) | Requests per minute per API key (per client address without keys), counted per process: 429 `rate_limited` |
| `max_concurrent_requests_per_key` | 0 (off) | Requests in progress at once per key or address, streams included until they end: 429 `too_many_requests` |
| `request_timeout_s` | 300 | A request that has not started its response by then gets 504 `request_timeout`; 0 disables. A started stream is not cut (it is bounded by `generation.timeout_s`). Health routes and `/ui` are exempt |
| `ingestion_workers` | 1 | Threads that run ingestion jobs |
| `ingestion_queue_size` | 16 | Jobs that may wait for a worker: beyond it, 503 `ingestion_queue_full` |
| `ingestion_queue_bytes` | 512 MiB | Uploaded bytes held by waiting and running jobs: beyond it, 503 `ingestion_queue_full`; one upload larger than this gets 413 |

Per key, on `[[api.api_keys]]` (unset: the server-wide value, or no quota):

```toml
[[api.api_keys]]
name = "partner"
sha256 = "<hex sha256 of the key>"
rate_limit_per_minute = 30        # overrides api.rate_limit_per_minute; 0: unlimited
max_concurrent_requests = 2       # overrides api.max_concurrent_requests_per_key; 0: unlimited
queries_per_day = 500             # POST /query (and multi-step /retrieval) calls per UTC day
upload_bytes_per_day = 104857600  # uploaded bytes per UTC day
```

Over a daily quota a request gets 429 `quota_exceeded`. Quotas reset at 00:00 UTC and are
counted in the metadata store, so processes sharing a PostgreSQL store share them. A refused
request is not charged; an accepted query or upload is, even if it fails later. Only kinds with a
quota are counted. Every 429 and 503 above carries `Retry-After` in seconds.

`?wait=true` uploads wait for their turn in the same queue. When the server shuts down, jobs that
have not started are marked `failed`, and running jobs get 10 seconds to finish.

A synchronous route cannot be interrupted: after a 504 its work finishes in the background and
still counts against the caller's `max_concurrent_requests`. Retrieval and evaluation runs have no
daily quota; evaluation routes need a key with access to every document of the collection.

`GET /usage` answers:

```json
{"key": "partner", "day": "2026-12-04", "resets_at": "2026-12-05T00:00:00Z",
 "limits": {"rate_limit_per_minute": 30, "max_concurrent_requests": 2,
            "queries_per_day": 500, "upload_bytes_per_day": 104857600},
 "used": {"queries": 41, "upload_bytes": 5242880}}
```

### Evaluation sets and runs

- **Upload.** `POST .../eval-sets` takes multipart `name`, an optional `description` and `file`
  (`.jsonl` or `.csv`) and returns 201 with the set and `missing_documents`, the judged source keys
  that are not in the collection. A name already used in the collection is 409 `conflict`. A file
  that fails validation is 422 `eval_set_rejected`; `details` is a list of
  `{"line": n, "message": "..."}` (`line` is null for file-level problems). At most 100 problems are
  listed, followed by a closing problem, "only the first 100 problems are listed; fix them and
  upload again". A set over `evaluation.max_set_items` is reported as "the set has more than N
  questions" without reading the rest of the file. Grades are integers from 1 to 10, and text
  with a lone surrogate escape is rejected.
- **CSV.** Columns are comma-separated and their names are case-insensitive. A source key that ends
  in `:<digits>` is read as a key and a grade: `page:3` is the key `page` with grade 3. To keep
  such a key as it is, write `page:3:1`.
- **Runs.** `POST .../eval-sets/{id}/runs` returns 202 with the run, and the run proceeds in the
  background. Only one run can be queued or running on the server at a time, across all
  collections; a second start is 409 `evaluation_busy`, so a caller can tell that some collection
  has a run in progress. Answer runs need a generation model (503 `configuration_error` without
  one). `candidate_k` applies to the retrieval that produces the metrics; the retrieval inside an
  answer uses the server's `candidate_k`, as `POST /query` does.
- **Stopping the server.** Stopping the server ends a run in progress after its current question:
  the run is marked `interrupted` with the results stored so far. Shutdown waits at most 10 seconds
  for that question; a run still busy then is abandoned and marked `interrupted` at the next start.
  A run cut short by killing the process is also marked `interrupted` the next time the server
  starts, with the results stored so far. A run that was queued but never
  started (possible only after an internal error between start and execution) is marked
  `interrupted` the same way, which frees evaluation. Run one server per data directory: the
  startup of a second server marks the first one's running run `interrupted`.
- **Results.** `GET .../eval-runs/{id}/results` returns a page with `items`, `limit`, `offset`,
  `next_offset` and `total`. Its `limit` is at most 200; the other lists allow 500. `sort` by a
  metric the run did not compute (for example `ndcg@50` on a run with k up to 10) is 400
  `invalid_input` and lists the available metrics. Per-question metric values are not rounded;
  aggregates and differences in a comparison are rounded to 4 decimals.
- **Comparison.** `GET .../eval-runs/compare` returns `metrics`, `snapshot_changes`,
  `parameter_changes` and `questions` grouped as `regressed`, `improved`, `unchanged` and `errors`.
  Each metric carries `higher_is_better`, which is false for latency, `low_support_citation_rate`,
  `unsupported_rate` and `false_abstention_rate`. A question is classified on the difference
  rounded to 4 decimals and counts as unchanged when it is below 0.001. `regressed` and `improved`
  are ordered by the size of the change, `unchanged` by position in the set. `skipped` counts
  questions not compared because a run stopped early, `unscored` those without the metric, and
  `partial` says for each run whether its aggregates cover only part of the set.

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

curl -s -X POST localhost:8000/api/v1/collections/handbook/eval-sets \n  -F name=smoke -F file=@questions.jsonl

curl -s -X POST localhost:8000/api/v1/collections/handbook/eval-sets/<set-id>/runs \n  -H 'Content-Type: application/json' -d '{"mode": "hybrid", "k_values": [1, 5, 10]}'

curl -s 'localhost:8000/api/v1/collections/handbook/eval-runs/compare?base=<run-a>&candidate=<run-b>'
```

A retrieval response contains `hits` (each with `rank`, `score`, `score_kind`, `stage_scores`
and the chunk with its `metadata.location`) and a `trace` with `processed_query`, `mode`,
`stages[]` (`name`, `latency_ms`, `score_kind`, `candidates[]`) and `warnings`.

`/retrieval` and `/query` accept `multi_step` (`true`/`false`; unset: the server's
`retrieval.multi_step.enabled`): retrieval then runs in rounds whose follow-up queries the
generation model writes, and the trace gains a `multi_step` stage (`detail.rounds[]` with each
round's `query`, `hits`, `new_hits`, `retrieval_ms`, `generation_ms`, and `detail.stop_reason`).
A multi-step `/retrieval` calls the model, so it needs a generation provider and counts against
the key's daily query quota. See the
[configuration guide](../guides/configuration.md#multi-step-retrieval).

Both also accept `graph` (`true`/`false`; unset: the server's `retrieval.graph.enabled`): chunks
linked to the top hits by shared entities (document titles and names) are placed among the hits,
and the trace gains a `graph` stage (`detail.placed[]` with each placed chunk's `chunk_id`, `link`
and `query` scores, plus the seed, entity and neighbour counts, whether the request waited for the
graph to be built and whether it was stale after a write by another process).
It calls no model and is not charged against the query quota. See the
[configuration guide](../guides/configuration.md#graph-expansion).

`/query` also accepts `answerability_check` (`true`/`false`; unset: the server's
`grounding.answerability_check`): the model is first asked whether the sources state the answer,
and the query abstains when it says no. The answer then has `answerability` (`answerable`,
`reply`, `latency_ms`); it is absent (`null`) when the check did not run. See the
[configuration guide](../guides/configuration.md#answerability-check).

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
