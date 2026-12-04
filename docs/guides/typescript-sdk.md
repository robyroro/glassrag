# TypeScript client

`sdk/typescript` is a client for the REST API in TypeScript, package `rag-engine-client`. It has
no runtime dependencies: it uses the platform's `fetch`, so the same build runs in browsers,
Node 20.3+, Deno, Bun and edge runtimes. It is ESM only and ships its type declarations.

It is not on npm yet. Build it from the repository and install the folder, or a packed tarball:

```bash
cd sdk/typescript && npm ci && npm run build
npm install /path/to/rag-engine/sdk/typescript   # or: npm pack, then install the .tgz
```

```ts
import { RagEngineClient } from "rag-engine-client";

const rag = new RagEngineClient({ baseUrl: "http://127.0.0.1:8000", apiKey: "..." });

await rag.collections.create("handbook");
await rag.ingestion.upload("handbook", [new File([text], "networking.md")], { wait: true });
const answer = await rag.query("What does ECONNRESET mean?", "handbook");
console.log(answer.text);
for (const citation of answer.citations) {
  console.log(citation.marker, citation.document_title, citation.excerpt);
}
```

## Connecting

`new RagEngineClient({ baseUrl, apiKey, timeoutMs, maxRetries, headers, fetch })`

- `baseUrl` defaults to `http://127.0.0.1:8000` (without `/api/v1`).
- `apiKey` is sent as `Authorization: Bearer`. Where `process.env` exists (Node, Bun) it defaults
  to `RAG_ENGINE_API_KEY`; pass `null` or `""` to send none.
- `timeoutMs` (30 000) bounds each request; for a streamed answer, the wait until it starts.
- `maxRetries` (2): reads (GET) are retried on connection failures and on 429, 502, 503 and 504.
  429 and 503 wait for `Retry-After` (at most 30 s); otherwise 0.5 s, 1 s, 2 s, ... Uploads,
  queries, deletions and other writes are never repeated.
- `fetch` takes any compatible implementation (a proxy-aware fetch, a test double).

Every method takes, as its last argument or inside its options, `signal` (an `AbortSignal`) and
`timeoutMs` for that call. Aborting rejects with the signal's reason.

In a browser on another origin, add that origin to `api.cors_origins`. Keep long-lived keys out
of public pages: a key in browser code can be read by anyone who loads the page.

## Methods

| Area | Methods |
| --- | --- |
| Server | `health()`, `ready()` (an unavailable store is a result), `models()`, `metrics()`, `usage()` |
| Collections | `collections.list({ limit, offset })`, `iter()`, `get(name)`, `create(name)`, `delete(name)` |
| Documents | `documents.list(collection, { query, limit, offset })`, `iter(collection, { query })`, `get`, `chunks`, `delete`, `deleteMany(collection, ids)`, `updateMetadata(collection, id, { set, remove })`, `updateMetadataMany`, `setAccessGroups(collection, id, groups)` |
| Ingestion | `ingestion.upload(collection, files, { metadata, access_groups, wait })`, `get(jobId)`, `wait(job, { waitTimeoutMs, intervalMs })` |
| Retrieval | `retrieve(query, collection, { top_k, mode, filters, rerank, candidate_k })` |
| Answers | `query(question, collection, { top_k, mode, filters, rerank, budget_tokens, temperature, max_tokens })`, `queryStream(...)` |
| Evaluation | `evaluation.uploadSet(collection, name, file, { description })`, `listSets`, `iterSets`, `getSet`, `deleteSet`, `startRun(collection, setId, options)`, `listRuns`, `iterRuns`, `getRun`, `cancelRun`, `deleteRun`, `wait(run)`, `results(collection, runId, { sort, errorsOnly })`, `iterResults`, `compare(collection, base, candidate, { metric })` |

Options left out are not sent, so the server's configuration applies. Option names in request
bodies follow the API (`top_k`); the client's own settings are camelCase (`timeoutMs`).

`iter...` methods are async iterators over every page:

```ts
for await (const document of rag.documents.iter("handbook", { query: "network" })) {
  console.log(document.source_key);
}
```

Files are `File` or `Blob` objects with a name, or `{ name, data, type }` where `data` is a
`Blob`, bytes or a string. Ingestion jobs wait up to 5 minutes by default; evaluation runs wait
without a limit (giving up does not cancel the run).

## Streamed answers

```ts
const stream = await rag.queryStream("What does ECONNRESET mean?", "handbook");
for await (const event of stream) {
  if (event.type === "delta") process.stdout.write(event.data);
}
console.log(stream.answer?.citations);
```

`queryStream` resolves once the response has started, so HTTP errors (a quota, a missing
collection) reject it. The events are `retrieval`, `context`, `delta` (text) and `answer`.
Breaking out of the loop cancels the response and the server stops generating;
`await stream.finalAnswer()` reads to the end instead. `stream.text` holds the text so far.

## Errors

| Class | When |
| --- | --- |
| `ApiError` | An error status: `status`, `code` (as in [the REST reference](../api/rest.md)), `message`, `details`, `requestId`, `retryAfter` (seconds, when the server said) |
| `StreamError` | A streamed answer failed after it started (`stream_interrupted`, `stream_incomplete`, the server's error code); `status` is 200 and it carries `retrieval`, `context` and `text` received |
| `TransportError` | The server could not be reached or did not answer within `timeoutMs` |
| `WaitTimeoutError` | `wait` gave up; `last` is the last state read |

All extend `RagEngineError`, which has a `code`.

## Types

The package exports the API's models as types (`Answer`, `RetrievalResult`, `CollectionInfo`,
`DocumentInfo`, `IngestionJob`, `EvalRun`, `Usage`, ...). Responses are not validated at
runtime, and fields a newer server adds pass through. A test in the server's suite fails when an
API path has no method in the client, so the two change together.
