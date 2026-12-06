"""The synchronous client."""

from __future__ import annotations

import builtins
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from types import TracebackType
from typing import Any, Self, TypeVar

import httpx

from rag_engine.client import _operations as ops
from rag_engine.client._sse import SseParser
from rag_engine.client._stream import StreamState
from rag_engine.client._transport import (
    API_PREFIX,
    DEFAULT_BASE_URL,
    backoff,
    default_headers,
    error_from_response,
    new_request_id,
    response_request_id,
    retry_delay,
    should_retry_status,
)
from rag_engine.client._uploads import FileInput, multipart
from rag_engine.client.errors import TransportError, WaitTimeoutError
from rag_engine.client.models import (
    DeletedDocument,
    Health,
    IngestionJob,
    ModelInfo,
    Page,
    Readiness,
    ResultPage,
    Usage,
)
from rag_engine.core.models import (
    Answer,
    BulkDeleteReport,
    CollectionInfo,
    Document,
    DocumentChunk,
    Metadata,
    MetadataFilter,
    MetadataUpdateReport,
    QueryEvent,
    RetrievalMode,
    RetrievalResult,
)
from rag_engine.evaluation.models import (
    EvalComparison,
    EvalResult,
    EvalRun,
    EvalSet,
    EvalSetCreated,
    EvalSetSummary,
)

T = TypeVar("T")


class Client:
    """A client for a rag-engine server.

    ``api_key`` defaults to the RAG_ENGINE_API_KEY environment variable. With ``http_client``,
    that client is used as is (its base URL, timeout and transport apply; ``base_url`` and
    ``timeout`` are ignored) and it is not closed by :meth:`close`.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        api_key: str | None = None,
        timeout: float = 30.0,
        stream_timeout: float | None = None,
        max_retries: int = 2,
        headers: Mapping[str, str] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._headers = default_headers(api_key, headers)
        self._owns_http = http_client is None
        self._http = (
            http_client
            if http_client is not None
            else httpx.Client(base_url=base_url, timeout=timeout)
        )
        self._timeout = timeout
        self._stream_timeout = stream_timeout
        self._max_retries = max_retries
        self._sleep: Callable[[float], None] = time.sleep
        self._clock: Callable[[], float] = time.monotonic
        self.collections = Collections(self)
        self.documents = Documents(self)
        self.ingestion = Ingestion(self)
        self.evaluation = Evaluation(self)

    # -- lifecycle ------------------------------------------------------------

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # -- execution ------------------------------------------------------------

    def _run(self, op: ops.Operation[T]) -> T:
        attempt = 0
        while True:
            request_id = new_request_id()
            try:
                with multipart(op.uploads) as files:
                    response = self._http.request(
                        op.method,
                        API_PREFIX + op.path,
                        params=op.params,
                        json=op.json,
                        data=op.data,
                        files=files or None,
                        headers={**self._headers, "X-Request-ID": request_id},
                    )
            except httpx.TransportError as exc:
                if op.retry and attempt < self._max_retries:
                    self._sleep(backoff(attempt))
                    attempt += 1
                    continue
                raise TransportError(
                    f"could not reach the server: {exc}", request_id=request_id
                ) from exc
            if (
                op.retry
                and attempt < self._max_retries
                and should_retry_status(response.status_code)
            ):
                self._sleep(retry_delay(attempt, response))
                attempt += 1
                continue
            return ops.finish(op, response, request_id)

    def _pages(self, fetch: Callable[[int], Page[T]]) -> Iterator[T]:
        offset: int | None = 0
        while offset is not None:
            current = fetch(offset)
            yield from current.items
            offset = current.next_offset

    def _wait(
        self,
        poll: Callable[[], T],
        done: Callable[[T], bool],
        describe: Callable[[T], str],
        timeout: float | None,
        interval: float,
    ) -> T:
        deadline = None if timeout is None else self._clock() + timeout
        while True:
            current = poll()
            if done(current):
                return current
            if deadline is not None and self._clock() >= deadline:
                raise WaitTimeoutError(f"{describe(current)} after {timeout} s", current)
            self._sleep(interval)

    # -- top-level endpoints ----------------------------------------------------

    def health(self) -> Health:
        return self._run(ops.health())

    def ready(self) -> Readiness:
        return self._run(ops.ready())

    def models(self) -> ModelInfo:
        return self._run(ops.models())

    def metrics(self) -> dict[str, Any]:
        return self._run(ops.metrics())

    def usage(self) -> Usage:
        """This API key's limits and today's usage."""
        return self._run(ops.usage())

    def retrieve(
        self,
        query: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        candidate_k: int | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
    ) -> RetrievalResult:
        options = {
            "top_k": top_k,
            "mode": mode,
            "filters": filters,
            "rerank": rerank,
            "candidate_k": candidate_k,
            "multi_step": multi_step,
            "graph": graph,
        }
        return self._run(ops.retrieve(query, collection, options))

    def query(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
        answerability_check: bool | None = None,
    ) -> Answer:
        options = _query_options(
            top_k,
            mode,
            filters,
            rerank,
            budget_tokens,
            temperature,
            max_tokens,
            multi_step,
            graph,
            answerability_check,
        )
        return self._run(ops.query(question, collection, options))

    def query_stream(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
        answerability_check: bool | None = None,
    ) -> QueryStream:
        options = _query_options(
            top_k,
            mode,
            filters,
            rerank,
            budget_tokens,
            temperature,
            max_tokens,
            multi_step,
            graph,
            answerability_check,
        )
        return QueryStream(self, ops.query_body(question, collection, options, stream=True))


def _query_options(
    top_k: int | None,
    mode: RetrievalMode | str | None,
    filters: MetadataFilter | None,
    rerank: bool | None,
    budget_tokens: int | None,
    temperature: float | None,
    max_tokens: int | None,
    multi_step: bool | None,
    graph: bool | None,
    answerability_check: bool | None,
) -> dict[str, Any]:
    return {
        "top_k": top_k,
        "mode": mode,
        "filters": filters,
        "rerank": rerank,
        "budget_tokens": budget_tokens,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "multi_step": multi_step,
        "graph": graph,
        "answerability_check": answerability_check,
    }


class QueryStream:
    """The events of one streamed query.

    Use it as a context manager and iterate over it; leaving the block closes the connection,
    so the server stops generating. ``answer`` is set once the final event has arrived. A
    stream can be read once.
    """

    def __init__(self, client: Client, body: dict[str, Any]) -> None:
        self._client = client
        self._body = body
        self._response: httpx.Response | None = None
        self._state: StreamState | None = None
        self._read = False
        self.answer: Answer | None = None

    def __enter__(self) -> Self:
        self._open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _open(self) -> tuple[httpx.Response, StreamState]:
        if self._response is not None and self._state is not None:
            return self._response, self._state
        client = self._client
        request_id = new_request_id()
        request = client._http.build_request(
            "POST",
            API_PREFIX + "/query",
            json=self._body,
            headers={
                **client._headers,
                "X-Request-ID": request_id,
                "Accept": "text/event-stream",
            },
            timeout=httpx.Timeout(client._timeout, read=client._stream_timeout),
        )
        try:
            response = client._http.send(request, stream=True)
        except httpx.TransportError as exc:
            raise TransportError(
                f"could not reach the server: {exc}", request_id=request_id
            ) from exc
        if response.is_error:
            try:
                response.read()
            finally:
                response.close()
            raise error_from_response(response, request_id)
        self._response = response
        self._state = StreamState(response_request_id(response, request_id))
        return response, self._state

    def __iter__(self) -> Iterator[QueryEvent]:
        if self._read:
            raise RuntimeError("a query stream can be read only once")
        self._read = True
        response, state = self._open()
        parser = SseParser()
        try:
            for text in response.iter_text():
                for server_event in parser.feed(text):
                    event = state.handle(server_event)
                    if event is None:
                        continue
                    if event.type == "answer":
                        self.answer = event.data
                    yield event
            self.answer = state.finish()
        except httpx.TransportError as exc:
            raise state.error("stream_interrupted", f"the stream was interrupted: {exc}") from exc
        finally:
            self.close()

    def close(self) -> None:
        if self._response is not None:
            self._response.close()


class _Namespace:
    def __init__(self, client: Client) -> None:
        self._client = client


class Collections(_Namespace):
    def list(self, limit: int = 100, offset: int = 0) -> Page[CollectionInfo]:
        return self._client._run(ops.list_collections(limit, offset))

    def iter(self) -> Iterator[CollectionInfo]:
        return self._client._pages(lambda offset: self.list(ops.LIST_LIMIT, offset))

    def get(self, name: str) -> CollectionInfo:
        return self._client._run(ops.get_collection(name))

    def create(self, name: str) -> CollectionInfo:
        return self._client._run(ops.create_collection(name))

    def delete(self, name: str) -> None:
        self._client._run(ops.delete_collection(name))


class Documents(_Namespace):
    def list(
        self, collection: str, limit: int = 100, offset: int = 0, *, query: str | None = None
    ) -> Page[Document]:
        """One page of documents by source key; ``query`` keeps those whose title or source key
        contains it."""
        return self._client._run(ops.list_documents(collection, limit, offset, query))

    def iter(self, collection: str, *, query: str | None = None) -> Iterator[Document]:
        return self._client._pages(
            lambda offset: self.list(collection, ops.LIST_LIMIT, offset, query=query)
        )

    def get(self, collection: str, document_id: str) -> Document:
        return self._client._run(ops.get_document(collection, document_id))

    def chunks(self, collection: str, document_id: str) -> builtins.list[DocumentChunk]:
        return self._client._run(ops.list_chunks(collection, document_id))

    def delete(self, collection: str, document_id: str) -> DeletedDocument:
        return self._client._run(ops.delete_document(collection, document_id))

    def delete_many(self, collection: str, document_ids: Sequence[str]) -> BulkDeleteReport:
        """Delete up to 500 documents; IDs not in the collection come back in ``missing``."""
        return self._client._run(ops.delete_documents(collection, document_ids))

    def update_metadata(
        self,
        collection: str,
        document_id: str,
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
    ) -> Document:
        """Set and remove metadata keys without re-indexing the document."""
        return self._client._run(ops.update_document_metadata(collection, document_id, set, remove))

    def update_metadata_many(
        self,
        collection: str,
        document_ids: Sequence[str],
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
    ) -> MetadataUpdateReport:
        """Apply one metadata patch to up to 500 documents; unknown IDs come back in
        ``missing``."""
        return self._client._run(
            ops.update_documents_metadata(collection, document_ids, set, remove)
        )

    def set_access_groups(
        self, collection: str, document_id: str, groups: Sequence[str]
    ) -> Document:
        """Replace the document's access groups (``[]``: visible to every API key)."""
        return self._client._run(ops.set_access_groups(collection, document_id, groups))


class Ingestion(_Namespace):
    def upload(
        self,
        collection: str,
        files: Sequence[FileInput],
        *,
        metadata: Mapping[str, Any] | None = None,
        wait: bool = False,
        access_groups: Sequence[str] | None = None,
    ) -> IngestionJob:
        """Upload files; with ``wait`` the server ingests them before answering.

        ``access_groups`` sets the documents' groups (``[]``: none); unset, a replaced document
        keeps its groups and a new one gets those of the API key."""
        return self._client._run(
            ops.upload(collection, files, metadata, wait=wait, access_groups=access_groups)
        )

    def get(self, job_id: str) -> IngestionJob:
        return self._client._run(ops.ingestion_job(job_id))

    def wait(
        self, job: IngestionJob | str, *, timeout: float | None = 300.0, interval: float = 1.0
    ) -> IngestionJob:
        """Poll until the job is completed or failed; WaitTimeoutError after ``timeout``."""
        job_id = job if isinstance(job, str) else job.id
        return self._client._wait(
            lambda: self.get(job_id),
            lambda current: current.status in ops.JOB_FINAL,
            lambda current: f"ingestion job {job_id} is still {current.status}",
            timeout,
            interval,
        )


class Evaluation(_Namespace):
    def upload_set(
        self, collection: str, name: str, file: FileInput, *, description: str | None = None
    ) -> EvalSetCreated:
        return self._client._run(ops.upload_set(collection, name, file, description))

    def list_sets(self, collection: str, limit: int = 100, offset: int = 0) -> Page[EvalSetSummary]:
        return self._client._run(ops.list_sets(collection, limit, offset))

    def iter_sets(self, collection: str) -> Iterator[EvalSetSummary]:
        return self._client._pages(
            lambda offset: self.list_sets(collection, ops.LIST_LIMIT, offset)
        )

    def get_set(self, collection: str, set_id: str) -> EvalSet:
        return self._client._run(ops.get_set(collection, set_id))

    def delete_set(self, collection: str, set_id: str) -> None:
        self._client._run(ops.delete_set(collection, set_id))

    def start_run(
        self,
        collection: str,
        set_id: str,
        *,
        mode: RetrievalMode | str | None = None,
        rerank: bool | None = None,
        candidate_k: int | None = None,
        filters: MetadataFilter | None = None,
        k_values: Sequence[int] | None = None,
        answers: bool = False,
        top_k: int | None = None,
        budget_tokens: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> EvalRun:
        params = ops.compact(
            mode=mode,
            rerank=rerank,
            candidate_k=candidate_k,
            filters=filters,
            k_values=builtins.list(k_values) if k_values is not None else None,
            answers=answers,
            top_k=top_k,
            budget_tokens=budget_tokens,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return self._client._run(ops.start_run(collection, set_id, params))

    def list_runs(
        self, collection: str, set_id: str, limit: int = 100, offset: int = 0
    ) -> Page[EvalRun]:
        return self._client._run(ops.list_runs(collection, set_id, limit, offset))

    def get_run(self, collection: str, run_id: str) -> EvalRun:
        return self._client._run(ops.get_run(collection, run_id))

    def cancel_run(self, collection: str, run_id: str) -> EvalRun:
        return self._client._run(ops.cancel_run(collection, run_id))

    def delete_run(self, collection: str, run_id: str) -> None:
        self._client._run(ops.delete_run(collection, run_id))

    def wait(
        self,
        run: EvalRun | str,
        *,
        collection: str | None = None,
        timeout: float | None = None,
        interval: float = 1.0,
    ) -> EvalRun:
        """Poll until the run ends; stopping the wait does not cancel the run."""
        if isinstance(run, EvalRun):
            collection, run_id = run.collection, run.id
        elif collection is None:
            raise ValueError("pass collection= when waiting for a run by its ID")
        else:
            run_id = run
        where = collection
        return self._client._wait(
            lambda: self.get_run(where, run_id),
            lambda current: current.status in ops.RUN_FINAL,
            lambda current: f"evaluation run {run_id} is still {current.status}",
            timeout,
            interval,
        )

    def results(
        self,
        collection: str,
        run_id: str,
        *,
        sort: str = "position",
        errors_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> ResultPage:
        return self._client._run(ops.results(collection, run_id, sort, errors_only, limit, offset))

    def iter_results(
        self, collection: str, run_id: str, *, sort: str = "position", errors_only: bool = False
    ) -> Iterator[EvalResult]:
        def fetch(offset: int) -> ResultPage:
            return self.results(
                collection,
                run_id,
                sort=sort,
                errors_only=errors_only,
                limit=ops.RESULTS_LIMIT,
                offset=offset,
            )

        return self._client._pages(fetch)

    def compare(
        self, collection: str, base: str, candidate: str, *, metric: str | None = None
    ) -> EvalComparison:
        return self._client._run(ops.compare(collection, base, candidate, metric))
