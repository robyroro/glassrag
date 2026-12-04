# Python client

`rag_engine.client` talks to a rag-engine server over its REST API. It ships with the
`rag-engine` package (`pip install rag-engine`) and returns the same models as the in-process
`RAGEngine`: `Answer`, `RetrievalResult`, `CollectionInfo`, `Document`, `QueryEvent`.

```python
from rag_engine.client import Client

with Client("http://127.0.0.1:8000", api_key="...") as rag:
    rag.collections.create("handbook")
    rag.ingestion.upload("handbook", ["docs/networking.md"], wait=True)
    answer = rag.query("What does ECONNRESET mean?", collection="handbook")
    print(answer.text)
    for citation in answer.citations:
        print(citation.marker, citation.document_title, citation.excerpt)
```

## Connecting

`Client(base_url, *, api_key=None, timeout=30.0, stream_timeout=None, max_retries=2,
headers=None, http_client=None)`

- `api_key` defaults to the `RAG_ENGINE_API_KEY` environment variable and is sent as
  `Authorization: Bearer`. Pass `api_key=""` to send no key even when the variable is set.
- `timeout` applies to each request; `stream_timeout` is the longest wait between two events of
  a streamed answer (no limit by default, since a slow model can pause).
- `http_client` takes an `httpx.Client` you configured (proxies, certificates, a test
  transport). Its own base URL and timeout apply, and the client does not close it.

Close the client with `close()` or use it as a context manager.

## Collections, documents and ingestion

```python
rag.collections.list()               # one page: items, limit, offset, next_offset
for info in rag.collections.iter():  # every collection, page after page
    print(info.name, info.document_count)

job = rag.ingestion.upload(
    "handbook",
    ["docs/errors.md", ("notes.md", b"# Notes"), open("table.csv", "rb")],
    metadata={"team": "platform"},
)
job = rag.ingestion.wait(job, timeout=300)   # polls until completed or failed
for item in job.items:
    print(item.source, item.status, item.error)

for document in rag.documents.iter("handbook"):
    chunks = rag.documents.chunks("handbook", document.id)

# Search, retag and delete without re-indexing.
guides = [d.id for d in rag.documents.iter("handbook", query="guide")]
report = rag.documents.update_metadata_many(
    "handbook", guides, set={"team": "docs"}, remove=["draft"]
)
print(len(report.updated), report.missing)
rag.documents.update_metadata("handbook", guides[0], set={"reviewed": True})
rag.documents.delete_many("handbook", guides[1:])
```

Metadata patches and bulk deletes take at most 500 IDs; IDs not in the collection come back in
`missing`.

Documents can be limited to [access groups](../api/rest.md#access-groups):
`upload(..., access_groups=["legal"])` sets them at ingestion (`[]` for none) and
`rag.documents.set_access_groups("handbook", document_id, ["legal", "hr"])` changes them without
re-indexing. A key restricted to groups sees and changes only its documents.

Files are given as paths, `(name, bytes)`, `(name, file)` or open binary files with a name.
Bare `bytes` are refused because the server picks the parser from the file name.
`upload(..., wait=True)` asks the server to ingest before answering. A job interrupted by a
server restart stays `running` on the server, so waiting for it ends with `WaitTimeoutError`.

## Retrieval and answers

```python
result = rag.retrieve("rotate API keys", "handbook", top_k=5, mode="hybrid")
for hit in result.hits:
    print(hit.rank, hit.score, hit.chunk.metadata.document_title)

answer = rag.query("How are API keys rotated?", "handbook", temperature=0.2)
```

Options left out use the server's configuration.

### Streaming

```python
with rag.query_stream("How are API keys rotated?", "handbook") as stream:
    for event in stream:            # retrieval, context, delta..., answer
        if event.type == "delta":
            print(event.data, end="", flush=True)
answer = stream.answer
```

Leaving the `with` block, also through `break`, closes the connection and stops generation. If
the server reports an error mid-stream, or the connection ends before the answer, `StreamError`
is raised with `retrieval`, `context` and the `text` received so far.

## Evaluation

```python
created = rag.evaluation.upload_set("handbook", "smoke", "questions.jsonl")
print(created.missing_documents)    # judged documents that are not in the collection

run = rag.evaluation.start_run("handbook", created.id, mode="dense", k_values=[1, 5, 10])
run = rag.evaluation.wait(run)      # completed, failed, cancelled or interrupted
print(run.aggregates.retrieval["ndcg@10"])

for result in rag.evaluation.iter_results("handbook", run.id, sort="ndcg@10"):
    print(result.item_id, result.error or result.metrics)

comparison = rag.evaluation.compare("handbook", base=older.id, candidate=run.id)
for question in comparison.questions.regressed:
    print(question.question, question.base, "→", question.candidate)
```

Stopping a `wait` does not stop the run on the server; call `cancel_run`. Only one run can be in
progress on a server; starting another raises `ApiError` with `code == "evaluation_busy"`.

## Errors

| Exception | When |
|---|---|
| `ApiError` | the server answered with an error: `status`, `code`, `message`, `request_id`, `details` |
| `TransportError` | the server could not be reached or did not answer in time |
| `StreamError` | a streamed answer failed after it started (an `ApiError` with status 200) |
| `WaitTimeoutError` | `wait` ran out of time; `last` holds the last state read |

All derive from `rag_engine.RagEngineError`. Compare `code` with the codes listed in
[the REST reference](../api/rest.md), for example `collection_not_found` or `evaluation_busy`.
`request_id` matches the server's logs.

Reads (`GET`) are retried up to `max_retries` times on connection errors, 429 and 503
(honouring `Retry-After`, up to 30 s) and 502 and 504, after 0.5 s and then 1 s.
`client.usage()` returns the key's limits and today's usage (`GET /usage`); a refused query or
upload raises `ApiError` with `code` `quota_exceeded`, `too_many_requests` or
`ingestion_queue_full`. Uploads, deletions, queries and
evaluation runs are never retried automatically.

## Async

`AsyncClient` has the same methods as coroutines:

```python
from rag_engine.client import AsyncClient

async with AsyncClient("http://127.0.0.1:8000") as rag:
    answer = await rag.query("Is PUT idempotent?", "handbook")
    async with rag.query_stream("Is PUT idempotent?", "handbook") as stream:
        async for event in stream:
            ...
    async for info in rag.collections.iter():
        ...
```

## Paging

`list`, `list_sets`, `list_runs` and `results` return one page; `iter`, `iter_sets` and
`iter_results` follow `next_offset` until the end. Offset paging can skip or repeat items when
the data changes while you iterate.

## Compatibility

The client ignores fields it does not know, so it keeps working with a newer server that adds
fields. `rag.health().version` reports the server's version.
