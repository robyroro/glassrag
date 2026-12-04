# TypeScript SDK — design

Date: 2026-12-04. Status: decided (third v0.5.0 item). Roadmap line: "A JavaScript/TypeScript
SDK for the REST API".

## Question

The Python SDK covers every endpoint, but web applications, Node services and edge functions
talk to the server with hand-written `fetch` calls and copied types (the web console keeps its
own copy in `web/src/api/types.ts`). What is the smallest client that gives JavaScript the same
surface and the same failure behaviour as the Python SDK, without tying it to one runtime?

## Shape

- `sdk/typescript`, package `rag-engine-client`: ESM only, written in TypeScript, built with
  `tsc` to `dist/` with declarations. No runtime dependencies: it uses the platform's `fetch`,
  `FormData`, `Blob`, `AbortController` and `ReadableStream`, so it runs unchanged in browsers,
  Node 20+, Deno, Bun and edge runtimes. A `fetch` option accepts any compatible implementation.
- One class, `RagEngineClient({ baseUrl, apiKey, timeoutMs, maxRetries, headers, fetch })`, with
  the Python client's surface in JavaScript naming: `health`, `ready`, `models`, `metrics`,
  `usage`, `retrieve`, `query`, `queryStream`, and the namespaces `collections`, `documents`,
  `ingestion`, `evaluation`. Paged lists have `iter...` async iterators; jobs and runs have
  `wait`.
- The API key defaults to `RAG_ENGINE_API_KEY` when a `process.env` exists (Node, Bun) and is
  sent as `Authorization: Bearer`.
- Types mirror the server's models (the web console's types plus `Health`, `Usage`, the request
  options). Responses are not validated at runtime: the server is the source of truth and a
  newer server may add fields.

## Behaviour

- Every request sends `X-Request-ID`; errors carry the server's request ID.
- Errors: `ApiError` (status, code, message, details, requestId) from the error envelope or the
  status line; `TransportError` when the server cannot be reached or does not answer within
  `timeoutMs` (default 30 s); `StreamError` (an `ApiError` with status 200) when a streamed
  answer fails after it started, carrying the retrieval, context and text received so far;
  `WaitTimeoutError` from `wait`, with the last state. All extend `RagEngineError`. Aborting
  through a caller's `AbortSignal` rejects with the signal's reason, not a `TransportError`.
- Only reads (GET) are retried: up to `maxRetries` (default 2) times on connection failures and
  429, 502, 503, 504. 429 and 503 honour `Retry-After` (capped at 30 s); otherwise 0.5 s, 1 s,
  2 s, ... capped at 8 s. Uploads, queries and deletions are never repeated.
- `ready()` returns the readiness body for 503 as well: an unavailable store is a result.
- `queryStream()` resolves once the response has started (HTTP errors reject it as `ApiError`)
  and yields typed events (`retrieval`, `context`, `delta`, `answer`). Leaving the loop early
  cancels the response, so the server stops generating. `finalAnswer()` reads to the end.
  `timeoutMs` bounds the wait for the response to start; the stream itself is bounded by the
  caller's signal and the server's generation timeout.
- Uploads take `Blob`/`File` objects or `{ name, data, type }` with `data` as a `Blob`, bytes or
  a string.

## Server change

Browsers calling the API from another origin need CORS to allow `PATCH` and `PUT` (metadata
updates and access groups were refused by the preflight) and to expose `X-Request-ID` and
`Retry-After` to scripts. Both are added to the CORS middleware.

## Keeping it in step

A Python test reads the server's OpenAPI document and fails when a path below `/api/v1` does not
appear in the SDK's source, so a new endpoint cannot ship without its client method. The web
console keeps its own types for now; moving it onto the SDK is a later change.

## Not in scope

Publishing to npm (a release step that needs an npm owner; until then the package installs from
the repository), runtime validation of responses, CommonJS builds, and a generated client.

## Tests

Unit tests with a fake `fetch` (requests built, error mapping, retries and `Retry-After`, no
retries for writes, timeouts and aborts, uploads, pagination, `wait`, the SSE parser on split
input, streamed queries, early exit and stream errors) and an integration test against the
offline test server (`tests/e2e/serve_console.py`), run in CI; the OpenAPI coverage test in
pytest.
