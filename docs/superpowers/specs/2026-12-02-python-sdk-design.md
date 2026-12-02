# Python SDK design (v0.2.0)

Date: 2026-12-02. Status: approved design; implemented (branch `python-sdk`).

## Purpose

The REST API is the way to use a rag-engine server from another process, but today a Python
caller writes its own `httpx` code: building multipart uploads, reading the SSE stream, mapping
the error envelope, polling ingestion jobs and evaluation runs, and following `next_offset`.

The SDK is a typed client for that API. Success means a script or service can create a
collection, upload files, retrieve, ask (with or without streaming), run an evaluation set, wait
for it and compare runs, in a few lines, with the same result types as the in-process
`RAGEngine`, so code written against the engine moves to a remote server with few changes.

## Scope

In this design:

1. `rag_engine.client`: `Client` and `AsyncClient` covering every `/api/v1` endpoint, including
   streaming queries and live evaluation.
2. Helpers: uploads from paths, bytes or open files; waiting for an ingestion job or an
   evaluation run; iterating over every page of a list.
3. Typed evaluation models shared by the API and the client, so the OpenAPI schema describes
   evaluation runs, results and comparisons instead of `dict[str, Any]`.
4. A guide, an example script, and README, CHANGELOG and ROADMAP updates.

Out of scope: CLI commands that talk to a server through the SDK, a JavaScript SDK, code
generated from OpenAPI, client-side caching or rate limiting, and checking client and server
versions against each other (`health().version` reports the server's).

Delivery is one plan and one pull request.

## Decisions

- **Distribution:** a subpackage of the existing `rag-engine` distribution, not a second wheel.
  One version and one release; the client reuses the engine's models. Installing it still pulls
  the engine's core dependencies (numpy, pypdf, python-docx, typer); a separate lightweight
  wheel can be split out later if users ask for it.
- **Sync and async:** both, with identical method names. Each endpoint is described once; the
  two clients only execute those descriptions.
- **Shape:** resource namespaces (`rag.collections`, `rag.documents`, `rag.ingestion`,
  `rag.evaluation`) plus top-level `retrieve`, `query` and `query_stream`. Every method that
  acts on a collection takes it as an argument.
- **Imports:** `rag_engine.client` imports only `httpx`, pydantic, `rag_engine.core.models`,
  `rag_engine.core.errors` and `rag_engine.evaluation.models`, never the engine, so importing it
  loads no numpy and starts quickly.

## Architecture

### Units

| Unit | Responsibility |
|---|---|
| `client/__init__.py` | exports `Client`, `AsyncClient`, the errors, `QueryStream`, `AsyncQueryStream` and the API models |
| `client/_operations.py` | one function per endpoint returning an `Operation`: method, path, query parameters, JSON body or multipart parts, whether it is retried, and a parser from the response to the result type |
| `client/_sync.py` | `Client`, its namespaces and `QueryStream`; each method runs one operation through an `httpx.Client` |
| `client/_async.py` | the same for `AsyncClient` over `httpx.AsyncClient` |
| `client/_sse.py` | an incremental SSE parser fed with text chunks, shared by both clients |
| `client/_stream.py` | turns server events into `QueryEvent`s and `StreamError`s, keeping what has arrived; shared by both clients |
| `client/_uploads.py` | turns paths, `(name, bytes)`, `(name, file)` and open files into multipart parts, and closes what it opened |
| `client/_transport.py` | request IDs, headers, the retry policy and error mapping, shared by both clients |
| `client/errors.py` | `ClientError` (base), `ApiError`, `TransportError`, `StreamError`, `WaitTimeoutError` |
| `client/models.py` | API-only models: `Page[T]`, `ResultPage`, `IngestionJob`, `Health`, `Readiness`, `ModelInfo`, `DeletedDocument` |
| `evaluation/models.py` (new) | `EvalItem`, `EvalSet`, `EvalSetSummary`, `EvalSetCreated`, `MissingDocument`, `RunParams` (moved from `live.py`), `EvalSnapshot`, `EvalAggregates`, `EvalAnswerSummary`, `LatencySummary`, `EvalRun`, `EvalResult` (with `RankedDocument`, `EvalAnswerRecord`, `EvalCitation`, `EvalError`), `MetricChange`, `FieldChange`, `ComparedQuestion`, `ErroredQuestion`, `EvalComparison` |
| `api/schemas.py`, `api/evaluation.py` | use the evaluation models as response models; responses do not change |
| `core/models.py` | `QueryEvent` moves here from `engine.py`, which re-exports it |

`EvalItem` and `RunParams` already exist (`evaluation/sets.py`, `evaluation/live.py`); they move
to the new module (their old modules import them back, so existing imports keep working), and the evaluator keeps
producing plain dictionaries that the response models validate. A result is a model with
optional fields (`error` set, or the retrieval fields set), because a discriminated union on
the presence of a key is not expressible in OpenAPI without a tag the stored results lack.

### Public surface

```python
Client(base_url="http://127.0.0.1:8000", *, api_key=None, timeout=30.0,
       stream_timeout=None, max_retries=2, headers=None, http_client=None)

rag.health() -> Health                 rag.ready() -> Readiness
rag.models() -> ModelInfo              rag.metrics() -> dict[str, Any]

rag.collections.list(limit=100, offset=0) -> Page[CollectionInfo]
rag.collections.iter() -> Iterator[CollectionInfo]
rag.collections.get(name) / .create(name) -> CollectionInfo
rag.collections.delete(name) -> None

rag.documents.list(collection, limit=100, offset=0) -> Page[Document]
rag.documents.iter(collection) -> Iterator[Document]
rag.documents.get(collection, document_id) -> Document
rag.documents.chunks(collection, document_id) -> list[DocumentChunk]
rag.documents.delete(collection, document_id) -> DeletedDocument

rag.ingestion.upload(collection, files, *, metadata=None, wait=False) -> IngestionJob
rag.ingestion.get(job_id) -> IngestionJob
rag.ingestion.wait(job, *, timeout=300.0, interval=1.0) -> IngestionJob

rag.retrieve(query, collection, *, top_k=None, mode=None, filters=None, rerank=None,
             candidate_k=None) -> RetrievalResult
rag.query(question, collection, *, top_k=None, mode=None, filters=None, rerank=None,
          budget_tokens=None, temperature=None, max_tokens=None) -> Answer
rag.query_stream(question, collection, **same options) -> QueryStream

rag.evaluation.upload_set(collection, name, file, *, description=None) -> EvalSetCreated
rag.evaluation.list_sets(collection, limit=100, offset=0) -> Page[EvalSetSummary]
rag.evaluation.iter_sets(collection) -> Iterator[EvalSetSummary]
rag.evaluation.get_set(collection, set_id) -> EvalSet
rag.evaluation.delete_set(collection, set_id) -> None
rag.evaluation.start_run(collection, set_id, *, mode=None, rerank=None, candidate_k=None,
                         filters=None, k_values=None, answers=False, top_k=None,
                         budget_tokens=None, temperature=None, max_tokens=None) -> EvalRun
rag.evaluation.list_runs(collection, set_id, limit=100, offset=0) -> Page[EvalRun]
rag.evaluation.get_run(collection, run_id) / .cancel_run(collection, run_id) -> EvalRun
rag.evaluation.delete_run(collection, run_id) -> None
rag.evaluation.wait(run, *, collection=None, timeout=None, interval=1.0) -> EvalRun
rag.evaluation.results(collection, run_id, *, sort="position", errors_only=False,
                       limit=50, offset=0) -> ResultPage
rag.evaluation.iter_results(collection, run_id, *, sort="position",
                            errors_only=False) -> Iterator[EvalResult]
rag.evaluation.compare(collection, base, candidate, *, metric=None) -> EvalComparison
```

`AsyncClient` has the same methods as coroutines; `iter*` methods are async generators and
`query_stream` returns an `AsyncQueryStream` used with `async with` and `async for`. A test
compares the two clients' namespaces, method names and parameters.

Options left as `None` are not sent, so the server's configuration applies. `api_key` defaults
to the `RAG_ENGINE_API_KEY` environment variable and is sent as `Authorization: Bearer`. An
injected `http_client` (any `httpx.Client` or `httpx.AsyncClient`, including FastAPI's
`TestClient`) is used as is, with its own base URL and timeout, and never closed by the SDK; otherwise the client owns its
connection pool and closes it in `close()` / `aclose()` or on leaving `with` / `async with`.

### Parsing

Responses are validated with `model_validate(data, extra="ignore")`, which applies to nested
models too. The engine's models forbid unknown fields to catch mistakes inside the engine; the
client ignores them so that a newer server, which may add fields, still works with an older
client. This needs `pydantic>=2.12`, the first release checked to accept `extra=` (older
releases do not install on Python 3.14); the dependency floor is raised accordingly.

## Errors

All client errors derive from `RagEngineError`, so one `except` catches local and remote errors.

| Error | Raised when | Carries |
|---|---|---|
| `ApiError` | the server answers 4xx or 5xx | `status`, `code`, `message`, `request_id`, `details` |
| `TransportError` | no answer: connection refused, DNS failure, timeout | `request_id`; the `httpx` exception as `__cause__` |
| `StreamError` (an `ApiError`) | the stream sends an `error` event or ends before `answer` | `retrieval`, `context` and the text received so far |
| `WaitTimeoutError` | `wait()` runs out of time | the last state read |

A response without the error envelope (for example an HTML page from a proxy) becomes
`ApiError` with `code="http_error"` and the status line as the message. There is no class per
error code: callers compare `err.code`, and `docs/api/rest.md` lists the codes.

Every request carries a generated `X-Request-ID`; the ID in the response wins if the server
replaced it, and errors report it.

**Retries:** only `GET` requests are retried, at most `max_retries` times (default 2), after
0.5 s and then 1 s, on connection errors, 429 (waiting for `Retry-After` when it is given, up to
30 s) and 502, 503 and 504. `POST` and `DELETE` are never retried, so an upload or a run never
starts twice.

## Streaming

```python
with rag.query_stream("Is PUT idempotent?", collection="handbook") as stream:
    for event in stream:              # QueryEvent: retrieval, context, delta, answer
        if event.type == "delta":
            print(event.data, end="")
answer = stream.answer                # the Answer, once the final event has arrived
```

- Events are the engine's `QueryEvent`, with `data` parsed into `RetrievalResult`,
  `AssembledContext`, `str` or `Answer`, as `RAGEngine.stream_query()` yields them.
- Leaving the `with` block, including through `break` or an exception, closes the HTTP
  response, so the server stops generating. Iterating outside a `with` block also works and
  closes the response when the stream ends.
- An `error` event or a connection that ends before `answer` raises `StreamError` with what was
  received.
- `stream_timeout` (default `None`, no limit) is the read timeout between events, separate from
  `timeout`, because a slow model can pause for a long time.
- A 4xx or 5xx before the stream starts (for example 503 `configuration_error` without a
  generation model) raises `ApiError` when the stream is opened.

## Helpers

- **Uploads.** `files` is a list whose entries are a `str` or `Path`, a `(name, bytes)` or
  `(name, file)` tuple, or an open binary file with a `name`. Paths are opened just before the
  request and closed after it. Bare `bytes` raise `TypeError` because the server chooses the
  parser by extension and derives the source key from the name. Upload limits stay on the
  server. `metadata` is a flat dictionary sent as JSON. `upload_set` takes one such file;
  its extension selects JSONL or CSV.
- **Waiting.** `ingestion.upload(..., wait=True)` uses the server's `?wait=true` and returns the
  finished job. `ingestion.wait(job)` accepts a job or its ID and polls until `completed` or
  `failed`. `evaluation.wait(run)` accepts a run, or an ID with `collection=`, and polls until
  `completed`, `failed`, `cancelled` or `interrupted`. Both return the final state rather than
  raising for a failed job or run, and raise `WaitTimeoutError` when `timeout` passes. Stopping
  a `wait` (for example with Ctrl+C) does not cancel the run on the server; `cancel_run` does.
  An ingestion job interrupted by a server restart stays `running`, so waiting for it ends in a
  timeout; the guide says so.
- **Pages.** `list`-style methods return one page. `iter`-style methods follow `next_offset`
  with the largest page each endpoint allows (500, or 200 for results) and yield items one by
  one. Offset paging can skip or repeat items when the data changes during iteration; the guide
  says so.

## Testing

1. **Unit, with `httpx.MockTransport`:** the request each operation builds (method, path,
   parameters, body, multipart parts); the SSE parser (events split across chunks, comments,
   multi-line `data`, an `error` event, a truncated stream); upload normalization and closing;
   error mapping (envelope, non-JSON body, transport failure); retries (`GET` retried on 503,
   on 429 with `Retry-After` and on a connection error, `POST` never retried); `wait` for every
   final state and for a timeout; parsing a response with an unknown field; the sync and async
   surfaces matching; `import rag_engine.client` not importing numpy or the engine.
2. **Integration, against the real FastAPI app in process** with the offline test engine and
   the fake generator: `Client` through `TestClient` runs collection, upload and wait, retrieve,
   query, a stream to its answer, an evaluation set, a run, wait, results, compare and deletion;
   a collection-scoped key produces 401 and 403 as `ApiError`; the same flow with
   `AsyncClient` through `httpx.ASGITransport`.
3. **API:** the existing evaluation endpoint tests pass unchanged, and the OpenAPI schema
   names the typed evaluation models.

## Documentation

`docs/guides/python-sdk.md` covers installation, authentication, each namespace with examples,
streaming, errors and codes, retries, waiting and paging, and `AsyncClient`. An example script,
`examples/sdk_quickstart.py`, runs against a local server. The README gains a short SDK section,
the CHANGELOG an entry, and the ROADMAP marks the Python SDK done.

## Risks

- **Two clients drift apart.** Mitigation: operations are defined once and a test compares the
  sync and async surfaces.
- **Evaluation response models reject stored results.** Results stored by the backend are
  dictionaries; if a model is stricter than what was stored, existing runs would fail to load.
  Mitigation: the models mirror what `live.py`, `aggregate.py` and `compare.py` produce, and the
  API tests read runs produced by those modules.
- **Heavy install for clients.** Installing the SDK pulls the engine's dependencies. Accepted
  for now; splitting a lightweight wheel later does not change the import path.
