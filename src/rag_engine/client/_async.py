"""The asynchronous client."""

from __future__ import annotations

import asyncio
import builtins
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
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


class AsyncClient:
    """An asyncio client for a rag-engine server, with the same methods as Client.

    ``api_key`` defaults to the RAG_ENGINE_API_KEY environment variable. With ``http_client``,
    that client is used as is (its base URL, timeout and transport apply; ``base_url`` and
    ``timeout`` are ignored) and it is not closed by :meth:`aclose`.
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
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._headers = default_headers(api_key, headers)
        self._owns_http = http_client is None
        self._http = (
            http_client
            if http_client is not None
            else httpx.AsyncClient(base_url=base_url, timeout=timeout)
        )
        self._timeout = timeout
        self._stream_timeout = stream_timeout
        self._max_retries = max_retries
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        self._clock: Callable[[], float] = time.monotonic
        self.collections = Collections(self)
        self.documents = Documents(self)
        self.ingestion = Ingestion(self)
        self.evaluation = Evaluation(self)

    # -- lifecycle ------------------------------------------------------------

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    # -- execution ------------------------------------------------------------

    async def _run(self, op: ops.Operation[T]) -> T:
        attempt = 0
        while True:
            request_id = new_request_id()
            try:
                with multipart(op.uploads) as files:
                    response = await self._http.request(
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
                    await self._sleep(backoff(attempt))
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
                await self._sleep(retry_delay(attempt, response))
                attempt += 1
                continue
            return ops.finish(op, response, request_id)

    async def _pages(self, fetch: Callable[[int], Awaitable[Page[T]]]) -> AsyncIterator[T]:
        offset: int | None = 0
        while offset is not None:
            current = await fetch(offset)
            for item in current.items:
                yield item
            offset = current.next_offset

    async def _wait(
        self,
        poll: Callable[[], Awaitable[T]],
        done: Callable[[T], bool],
        describe: Callable[[T], str],
        timeout: float | None,
        interval: float,
    ) -> T:
        deadline = None if timeout is None else self._clock() + timeout
        while True:
            current = await poll()
            if done(current):
                return current
            if deadline is not None and self._clock() >= deadline:
                raise WaitTimeoutError(f"{describe(current)} after {timeout} s", current)
            await self._sleep(interval)

    # -- top-level endpoints ----------------------------------------------------

    async def health(self) -> Health:
        return await self._run(ops.health())

    async def ready(self) -> Readiness:
        return await self._run(ops.ready())

    async def models(self) -> ModelInfo:
        return await self._run(ops.models())

    async def metrics(self) -> dict[str, Any]:
        return await self._run(ops.metrics())

    async def usage(self) -> Usage:
        """This API key's limits and today's usage."""
        return await self._run(ops.usage())

    async def retrieve(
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
        return await self._run(ops.retrieve(query, collection, options))

    async def query(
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
        return await self._run(ops.query(question, collection, options))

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
    ) -> AsyncQueryStream:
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
        return AsyncQueryStream(self, ops.query_body(question, collection, options, stream=True))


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


class AsyncQueryStream:
    """The events of one streamed query; use ``async with`` and ``async for``."""

    def __init__(self, client: AsyncClient, body: dict[str, Any]) -> None:
        self._client = client
        self._body = body
        self._response: httpx.Response | None = None
        self._state: StreamState | None = None
        self._read = False
        self.answer: Answer | None = None

    async def __aenter__(self) -> Self:
        await self._open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def _open(self) -> tuple[httpx.Response, StreamState]:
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
            response = await client._http.send(request, stream=True)
        except httpx.TransportError as exc:
            raise TransportError(
                f"could not reach the server: {exc}", request_id=request_id
            ) from exc
        if response.is_error:
            try:
                await response.aread()
            finally:
                await response.aclose()
            raise error_from_response(response, request_id)
        self._response = response
        self._state = StreamState(response_request_id(response, request_id))
        return response, self._state

    def __aiter__(self) -> AsyncIterator[QueryEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[QueryEvent]:
        if self._read:
            raise RuntimeError("a query stream can be read only once")
        self._read = True
        response, state = await self._open()
        parser = SseParser()
        try:
            async for text in response.aiter_text():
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
            await self.aclose()

    async def aclose(self) -> None:
        if self._response is not None:
            await self._response.aclose()


class _Namespace:
    def __init__(self, client: AsyncClient) -> None:
        self._client = client


class Collections(_Namespace):
    async def list(self, limit: int = 100, offset: int = 0) -> Page[CollectionInfo]:
        return await self._client._run(ops.list_collections(limit, offset))

    def iter(self) -> AsyncIterator[CollectionInfo]:
        return self._client._pages(lambda offset: self.list(ops.LIST_LIMIT, offset))

    async def get(self, name: str) -> CollectionInfo:
        return await self._client._run(ops.get_collection(name))

    async def create(self, name: str) -> CollectionInfo:
        return await self._client._run(ops.create_collection(name))

    async def delete(self, name: str) -> None:
        await self._client._run(ops.delete_collection(name))


class Documents(_Namespace):
    async def list(
        self, collection: str, limit: int = 100, offset: int = 0, *, query: str | None = None
    ) -> Page[Document]:
        """One page of documents by source key; ``query`` keeps those whose title or source key
        contains it."""
        return await self._client._run(ops.list_documents(collection, limit, offset, query))

    def iter(self, collection: str, *, query: str | None = None) -> AsyncIterator[Document]:
        return self._client._pages(
            lambda offset: self.list(collection, ops.LIST_LIMIT, offset, query=query)
        )

    async def get(self, collection: str, document_id: str) -> Document:
        return await self._client._run(ops.get_document(collection, document_id))

    async def chunks(self, collection: str, document_id: str) -> builtins.list[DocumentChunk]:
        return await self._client._run(ops.list_chunks(collection, document_id))

    async def delete(self, collection: str, document_id: str) -> DeletedDocument:
        return await self._client._run(ops.delete_document(collection, document_id))

    async def delete_many(self, collection: str, document_ids: Sequence[str]) -> BulkDeleteReport:
        """Delete up to 500 documents; IDs not in the collection come back in ``missing``."""
        return await self._client._run(ops.delete_documents(collection, document_ids))

    async def update_metadata(
        self,
        collection: str,
        document_id: str,
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
    ) -> Document:
        """Set and remove metadata keys without re-indexing the document."""
        return await self._client._run(
            ops.update_document_metadata(collection, document_id, set, remove)
        )

    async def update_metadata_many(
        self,
        collection: str,
        document_ids: Sequence[str],
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
    ) -> MetadataUpdateReport:
        """Apply one metadata patch to up to 500 documents; unknown IDs come back in
        ``missing``."""
        return await self._client._run(
            ops.update_documents_metadata(collection, document_ids, set, remove)
        )

    async def set_access_groups(
        self, collection: str, document_id: str, groups: Sequence[str]
    ) -> Document:
        """Replace the document's access groups (``[]``: visible to every API key)."""
        return await self._client._run(ops.set_access_groups(collection, document_id, groups))


class Ingestion(_Namespace):
    async def upload(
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
        return await self._client._run(
            ops.upload(collection, files, metadata, wait=wait, access_groups=access_groups)
        )

    async def get(self, job_id: str) -> IngestionJob:
        return await self._client._run(ops.ingestion_job(job_id))

    async def wait(
        self, job: IngestionJob | str, *, timeout: float | None = 300.0, interval: float = 1.0
    ) -> IngestionJob:
        """Poll until the job is completed or failed; WaitTimeoutError after ``timeout``."""
        job_id = job if isinstance(job, str) else job.id
        return await self._client._wait(
            lambda: self.get(job_id),
            lambda current: current.status in ops.JOB_FINAL,
            lambda current: f"ingestion job {job_id} is still {current.status}",
            timeout,
            interval,
        )


class Evaluation(_Namespace):
    async def upload_set(
        self, collection: str, name: str, file: FileInput, *, description: str | None = None
    ) -> EvalSetCreated:
        return await self._client._run(ops.upload_set(collection, name, file, description))

    async def list_sets(
        self, collection: str, limit: int = 100, offset: int = 0
    ) -> Page[EvalSetSummary]:
        return await self._client._run(ops.list_sets(collection, limit, offset))

    def iter_sets(self, collection: str) -> AsyncIterator[EvalSetSummary]:
        return self._client._pages(
            lambda offset: self.list_sets(collection, ops.LIST_LIMIT, offset)
        )

    async def get_set(self, collection: str, set_id: str) -> EvalSet:
        return await self._client._run(ops.get_set(collection, set_id))

    async def delete_set(self, collection: str, set_id: str) -> None:
        await self._client._run(ops.delete_set(collection, set_id))

    async def start_run(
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
        return await self._client._run(ops.start_run(collection, set_id, params))

    async def list_runs(
        self, collection: str, set_id: str, limit: int = 100, offset: int = 0
    ) -> Page[EvalRun]:
        return await self._client._run(ops.list_runs(collection, set_id, limit, offset))

    async def get_run(self, collection: str, run_id: str) -> EvalRun:
        return await self._client._run(ops.get_run(collection, run_id))

    async def cancel_run(self, collection: str, run_id: str) -> EvalRun:
        return await self._client._run(ops.cancel_run(collection, run_id))

    async def delete_run(self, collection: str, run_id: str) -> None:
        await self._client._run(ops.delete_run(collection, run_id))

    async def wait(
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
        return await self._client._wait(
            lambda: self.get_run(where, run_id),
            lambda current: current.status in ops.RUN_FINAL,
            lambda current: f"evaluation run {run_id} is still {current.status}",
            timeout,
            interval,
        )

    async def results(
        self,
        collection: str,
        run_id: str,
        *,
        sort: str = "position",
        errors_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> ResultPage:
        return await self._client._run(
            ops.results(collection, run_id, sort, errors_only, limit, offset)
        )

    def iter_results(
        self, collection: str, run_id: str, *, sort: str = "position", errors_only: bool = False
    ) -> AsyncIterator[EvalResult]:
        async def fetch(offset: int) -> ResultPage:
            return await self.results(
                collection,
                run_id,
                sort=sort,
                errors_only=errors_only,
                limit=ops.RESULTS_LIMIT,
                offset=offset,
            )

        return self._client._pages(fetch)

    async def compare(
        self, collection: str, base: str, candidate: str, *, metric: str | None = None
    ) -> EvalComparison:
        return await self._client._run(ops.compare(collection, base, candidate, metric))
