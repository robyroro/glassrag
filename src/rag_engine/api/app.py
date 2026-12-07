"""FastAPI application factory.

All routes are versioned under ``/api/v1``. Errors share one envelope::

    {"error": {"code": "collection_not_found", "message": "...", "request_id": "..."}}

Internal exception details and stack traces are logged server-side only.
"""

import asyncio
import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path, PurePath
from typing import Annotated, Any

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    Query,
    Request,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from rag_engine import __version__
from rag_engine.api.evaluation import add_evaluation_routes
from rag_engine.api.limits import (
    ConcurrencyLimiter,
    IngestionQueue,
    LimitError,
    QueueFullError,
    QuotaExceededError,
    Quotas,
    RateLimitedError,
    RequestLimits,
    TooManyRequestsError,
)
from rag_engine.api.schemas import (
    AccessGroupsUpdate,
    BulkDelete,
    BulkMetadataPatch,
    ChunkList,
    CollectionCreate,
    CollectionPage,
    DeletedDocument,
    DocumentPage,
    ErrorResponse,
    Health,
    IngestionJob,
    MetadataPatch,
    ModelInfo,
    QueryBody,
    Readiness,
    RetrievalBody,
    Usage,
    UsageLimits,
)
from rag_engine.api.security import (
    AuthenticationError,
    Authenticator,
    Principal,
    RateLimiter,
    check_bind_safety,
)
from rag_engine.api.ui import DEFAULT_UI_DIR, mount_ui
from rag_engine.config import ApiKeySettings, Settings, load_settings
from rag_engine.core.errors import (
    AccessDeniedError,
    ConfigurationError,
    ConflictError,
    DocumentNotFoundError,
    DocumentRejectedError,
    EvalSetRejectedError,
    GenerationError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    ProviderError,
    RagEngineError,
    UnsupportedFormatError,
)
from rag_engine.core.models import (
    Answer,
    BulkDeleteReport,
    CollectionInfo,
    Document,
    GenerationOptions,
    IngestionItemResult,
    MetadataUpdateReport,
    RetrievalResult,
    can_write,
    normalize_access_groups,
)
from rag_engine.engine import IngestionSource, RAGEngine
from rag_engine.evaluation.live import LiveEvaluator
from rag_engine.observability.metrics import RequestMetrics

logger = logging.getLogger(__name__)
API_PREFIX = "/api/v1"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_UNSAFE_FILENAME_RE = re.compile(r"[\x00-\x1f\x7f]")


def status_for(exc: RagEngineError) -> int:
    mapping: list[tuple[type[RagEngineError], int]] = [
        (AuthenticationError, 401),
        (AccessDeniedError, 403),
        (NotFoundError, 404),
        (ConflictError, 409),
        (PayloadTooLargeError, 413),
        (UnsupportedFormatError, 415),
        (DocumentRejectedError, 422),
        (EvalSetRejectedError, 422),
        (InvalidInputError, 400),
        (QueueFullError, 503),
        (RateLimitedError, 429),
        (QuotaExceededError, 429),
        (TooManyRequestsError, 429),
        (ConfigurationError, 503),
    ]
    for cls, status in mapping:
        if isinstance(exc, cls):
            return status
    if isinstance(exc, GenerationError) and exc.kind == "timeout":
        return 504
    if isinstance(exc, ProviderError):
        return 502
    return 500


def _error(
    code: str, message: str, status: int, request: Request, details: Any = None
) -> JSONResponse:
    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if details is not None:
        body["details"] = details
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    return JSONResponse({"error": body}, status_code=status, headers=headers)


def _safe_filename(name: str | None) -> str:
    base = PurePath((name or "upload").replace("\\", "/")).name
    base = _UNSAFE_FILENAME_RE.sub("", base).strip() or "upload"
    return base[:255]


def _access_groups_form(raw: str | None, caller: frozenset[str] | None) -> tuple[str, ...] | None:
    """Parse the ``access_groups`` form field: a JSON list, checked against the caller's groups."""
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise InvalidInputError("access_groups must be a JSON list of group names") from exc
    if not isinstance(value, list):
        raise InvalidInputError("access_groups must be a JSON list of group names")
    try:
        groups = normalize_access_groups(value)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
    if caller is not None and not can_write(groups, caller):
        raise AccessDeniedError(
            "access groups must be a non-empty subset of the groups of this API key"
        )
    return groups


def _page_offset(count: int, limit: int, offset: int) -> int | None:
    return offset + limit if count == limit else None


def create_app(
    settings: Settings | None = None,
    *,
    engine: RAGEngine | None = None,
    ui_dir: Path | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    check_bind_safety(settings.api)
    owns_engine = engine is None
    rag = engine or RAGEngine.from_settings(settings)
    evaluator = LiveEvaluator(rag)
    authenticator = Authenticator(settings.api)
    limiter = RateLimiter(settings.api.rate_limit_per_minute)
    metrics = RequestMetrics()
    api = settings.api
    concurrency = ConcurrencyLimiter()
    quotas = Quotas(rag.store)

    def _drop_job(job_id: str) -> None:
        job = rag.store.get_job(job_id)
        if job is not None:
            rag.store.save_job(
                job_id, job["collection"], "failed", job["total"], job["processed"], job["items"]
            )

    queue = IngestionQueue(
        workers=api.ingestion_workers,
        max_jobs=api.ingestion_queue_size,
        max_bytes=api.ingestion_queue_bytes,
        on_dropped=_drop_job,
    )

    def key_limits(who: Principal) -> ApiKeySettings | None:
        return authenticator.key_settings(who.name) if authenticator.enabled else None

    def identify(scope: Any) -> tuple[str, int] | None:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        default = api.max_concurrent_requests_per_key
        if not authenticator.enabled:
            client = scope.get("client")
            return f"address:{client[0] if client else 'unknown'}", default
        try:
            who = authenticator.authenticate(headers.get("authorization"), headers.get("x-api-key"))
        except AuthenticationError:
            return None
        limits = authenticator.key_settings(who.name)
        own = None if limits is None else limits.max_concurrent_requests
        return f"key:{who.name}", default if own is None else own

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Runs left queued or running by a previous process are marked interrupted.
        evaluator.recover()
        # Entity graphs build in the background; a query arriving first waits for its own.
        rag.warm_graphs()
        yield
        # Jobs that have not started are marked failed; running ones get a few seconds.
        await asyncio.to_thread(queue.shutdown)
        # A running evaluation stops after its current question instead of holding up shutdown.
        evaluator.shutdown()
        if owns_engine:
            rag.close()

    app = FastAPI(
        title="rag-engine",
        version=__version__,
        summary="Retrieval, context assembly and grounded generation over your own documents.",
        lifespan=lifespan,
        responses={
            400: {"model": ErrorResponse},
            401: {"model": ErrorResponse},
            403: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
        },
    )
    # Innermost middleware: the deadline and concurrency apply to the route itself.
    app.add_middleware(
        RequestLimits,
        timeout_s=api.request_timeout_s,
        prefix=API_PREFIX,
        exempt=(f"{API_PREFIX}/health",),
        identify=identify,
        limiter=concurrency,
    )
    if api.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=api.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "X-API-Key", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID", "Retry-After"],
        )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get("x-request-id", "")
        request.state.request_id = (
            incoming if _REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex
        )
        start = time.perf_counter()
        telemetry = rag.telemetry
        span = telemetry.start(
            request.method,
            {"http.request.method": request.method, "rag.request_id": request.state.request_id},
            kind="server",
            carrier=request.headers,
        )
        try:
            with span.activate():
                response = await call_next(request)
        except BaseException as exc:
            span.fail(exc)
            span.end()
            raise
        route = request.scope.get("route")
        route_path = getattr(route, "path", None)
        seconds = time.perf_counter() - start
        status = response.status_code
        if route_path is not None:
            span.rename(f"{request.method} {route_path}")
            span.set("http.route", route_path)
        span.set("http.response.status_code", status)
        if status >= 500:
            span.set_error(str(status))
        span.end()
        telemetry.record_request(request.method, route_path or "unmatched", status, seconds)
        metrics.record(request.method, route_path or "unmatched", status, seconds * 1000.0)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        # The console sets its own caching for static files; everything else is never cached.
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RagEngineError)
    async def engine_error(request: Request, exc: RagEngineError) -> JSONResponse:
        status = status_for(exc)
        if status >= 500 and not isinstance(exc, LimitError):
            logger.warning("request %s failed: %s", request.state.request_id, exc)
        response = _error(exc.code, str(exc), status, request, exc.details)
        retry_after = getattr(exc, "retry_after", None)
        if retry_after is not None:
            response.headers["Retry-After"] = str(retry_after)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg"), "type": e.get("type")}
            for e in exc.errors()
        ]
        return _error("invalid_request", "request validation failed", 422, request, details)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "unhandled error in request %s", getattr(request.state, "request_id", None)
        )
        return _error("internal_error", "an internal error occurred", 500, request)

    def principal(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
    ) -> Principal:
        who = authenticator.authenticate(authorization, x_api_key)
        identity = (
            who.name
            if authenticator.enabled
            else (request.client.host if request.client else "unknown")
        )
        limits = key_limits(who)
        wait = limiter.wait(identity, None if limits is None else limits.rate_limit_per_minute)
        if wait > 0:
            raise RateLimitedError("rate limit exceeded; retry later", retry_after=math.ceil(wait))
        return who

    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias

    # -- health / models / metrics -------------------------------------------

    @app.get(f"{API_PREFIX}/health", response_model=Health, tags=["health"])
    def health() -> Health:
        """Liveness: the process is up. Does not touch storage or models."""
        return Health(status="ok", version=__version__)

    @app.get(f"{API_PREFIX}/health/ready", response_model=Readiness, tags=["health"])
    def ready() -> JSONResponse:
        """Readiness: the metadata and vector stores respond."""
        checks: dict[str, bool] = {}
        try:
            rag.store.ping()
            checks["metadata_store"] = True
        except Exception:
            checks["metadata_store"] = False
        try:
            rag.vectors.collection_exists("readiness-probe")
            checks["vector_store"] = True
        except Exception:
            checks["vector_store"] = False
        ok = all(checks.values())
        body = Readiness(status="ready" if ok else "unavailable", checks=checks)
        return JSONResponse(body.model_dump(), status_code=200 if ok else 503)

    @app.get(f"{API_PREFIX}/models", response_model=ModelInfo, tags=["models"])
    def models(_: Caller) -> ModelInfo:
        """Configured embedding, reranking and generation models (no credentials)."""
        generator = rag.generator
        return ModelInfo(
            embedding={
                "provider": rag.embedder.provider,
                "model": rag.embedder.model,
                "dimension": rag.embedder.dimension,
            },
            reranker={"model": rag.reranker.model, "score_kind": rag.reranker.score_kind}
            if rag.reranker
            else None,
            generation={
                "provider": generator.provider,
                "model": generator.model,
                "remote": generator.is_remote,
            }
            if generator
            else None,
        )

    @app.get(f"{API_PREFIX}/metrics", tags=["metrics"])
    def metrics_snapshot(_: Caller) -> dict[str, Any]:
        """In-process request counts and recent latency percentiles, per route."""
        return metrics.snapshot()

    # -- collections ---------------------------------------------------------

    @app.get(f"{API_PREFIX}/collections", response_model=CollectionPage, tags=["collections"])
    def list_collections(
        who: Caller,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> CollectionPage:
        items = [c for c in rag.list_collections(limit, offset) if who.can_access(c.name)]
        return CollectionPage(
            items=items,
            limit=limit,
            offset=offset,
            next_offset=_page_offset(len(items), limit, offset),
        )

    @app.post(
        f"{API_PREFIX}/collections",
        response_model=CollectionInfo,
        status_code=201,
        tags=["collections"],
    )
    def create_collection(body: CollectionCreate, who: Caller) -> CollectionInfo:
        who.require(body.name, whole_collection=True)
        return rag.create_collection(body.name)

    @app.get(
        f"{API_PREFIX}/collections/{{name}}", response_model=CollectionInfo, tags=["collections"]
    )
    def get_collection(name: str, who: Caller) -> CollectionInfo:
        who.require(name)
        return rag.get_collection(name)

    @app.delete(f"{API_PREFIX}/collections/{{name}}", status_code=204, tags=["collections"])
    def delete_collection(name: str, who: Caller) -> Response:
        """Delete the collection with all documents, chunks, lexical postings and vectors."""
        who.require(name, whole_collection=True)
        rag.delete_collection(name)
        return Response(status_code=204)

    # -- documents -----------------------------------------------------------

    @app.get(
        f"{API_PREFIX}/collections/{{name}}/documents",
        response_model=DocumentPage,
        tags=["documents"],
    )
    def list_documents(
        name: str,
        who: Caller,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        q: Annotated[str | None, Query(max_length=200)] = None,
    ) -> DocumentPage:
        """List documents by source key; ``q`` keeps those whose title or source key contains
        it (ASCII case ignored). A key restricted to access groups sees only its documents."""
        who.require(name)
        items = rag.list_documents(name, limit, offset, q, who.groups)
        return DocumentPage(
            items=items,
            limit=limit,
            offset=offset,
            next_offset=_page_offset(len(items), limit, offset),
        )

    @app.get(
        f"{API_PREFIX}/collections/{{name}}/documents/{{document_id}}",
        response_model=Document,
        tags=["documents"],
    )
    def get_document(name: str, document_id: str, who: Caller) -> Document:
        who.require(name)
        return rag.get_document(name, document_id, who.groups)

    @app.get(
        f"{API_PREFIX}/collections/{{name}}/documents/{{document_id}}/chunks",
        response_model=ChunkList,
        tags=["documents"],
    )
    def list_chunks(name: str, document_id: str, who: Caller) -> ChunkList:
        who.require(name)
        return ChunkList(items=rag.list_chunks(name, document_id, who.groups))

    @app.delete(
        f"{API_PREFIX}/collections/{{name}}/documents/{{document_id}}",
        response_model=DeletedDocument,
        tags=["documents"],
    )
    def delete_document(name: str, document_id: str, who: Caller) -> DeletedDocument:
        """Delete a document and remove its chunks from the lexical and vector indexes."""
        who.require(name)
        return DeletedDocument(
            document_id=document_id,
            chunks_removed=rag.delete_document(name, document_id, who.groups),
        )

    @app.patch(
        f"{API_PREFIX}/collections/{{name}}/documents",
        response_model=MetadataUpdateReport,
        tags=["documents"],
    )
    def update_documents_metadata(
        name: str, body: BulkMetadataPatch, who: Caller
    ) -> MetadataUpdateReport:
        """Apply one metadata patch to several documents without re-indexing them.

        IDs not in the collection, or of documents the key may not change, are listed in
        ``missing``.
        """
        who.require(name)
        return rag.update_documents_metadata(
            name, body.document_ids, set=body.set, remove=body.remove, caller_groups=who.groups
        )

    @app.patch(
        f"{API_PREFIX}/collections/{{name}}/documents/{{document_id}}",
        response_model=Document,
        tags=["documents"],
    )
    def update_document_metadata(
        name: str, document_id: str, body: MetadataPatch, who: Caller
    ) -> Document:
        """Set and remove metadata keys without re-indexing; filters see the change at once."""
        who.require(name)
        return rag.update_document_metadata(
            name, document_id, set=body.set, remove=body.remove, caller_groups=who.groups
        )

    @app.put(
        f"{API_PREFIX}/collections/{{name}}/documents/{{document_id}}/access",
        response_model=Document,
        tags=["documents"],
    )
    def set_access_groups(
        name: str, document_id: str, body: AccessGroupsUpdate, who: Caller
    ) -> Document:
        """Replace the document's access groups without re-indexing it. A key restricted to
        access groups may change only documents it owns, to a non-empty subset of its groups."""
        who.require(name)
        report = rag.set_access_groups(
            name, [document_id], body.access_groups, caller_groups=who.groups
        )
        if not report.updated:
            raise DocumentNotFoundError(document_id)
        return report.updated[0]

    @app.post(
        f"{API_PREFIX}/collections/{{name}}/documents/delete",
        response_model=BulkDeleteReport,
        tags=["documents"],
    )
    def delete_documents(name: str, body: BulkDelete, who: Caller) -> BulkDeleteReport:
        """Delete several documents. IDs not in the collection, or of documents the key may
        not change, are listed in ``missing``."""
        who.require(name)
        return rag.delete_documents(name, body.document_ids, who.groups)

    # -- ingestion -----------------------------------------------------------

    def _run_job(
        job_id: str,
        collection: str,
        sources: list[IngestionSource],
        caller_groups: frozenset[str] | None = None,
    ) -> None:
        done: list[dict[str, Any]] = []

        def progress(processed: int, total: int, item: IngestionItemResult) -> None:
            done.append(item.model_dump(mode="json"))
            rag.store.save_job(job_id, collection, "running", total, processed, done)

        try:
            rag.ingest_sources(
                collection,
                sources,
                progress=progress,
                total=len(sources),
                caller_groups=caller_groups,
            )
            rag.store.save_job(job_id, collection, "completed", len(sources), len(done), done)
        except Exception:
            logger.exception("ingestion job %s failed", job_id)
            rag.store.save_job(job_id, collection, "failed", len(sources), len(done), done)

    @app.post(
        f"{API_PREFIX}/ingestion",
        response_model=IngestionJob,
        status_code=202,
        tags=["ingestion"],
        responses={413: {"model": ErrorResponse}},
    )
    async def ingest(
        who: Caller,
        collection: Annotated[str, Form()],
        files: Annotated[list[UploadFile], File(description="Documents to ingest.")],
        metadata: Annotated[
            str | None, Form(description="JSON object applied to every document.")
        ] = None,
        access_groups: Annotated[
            str | None,
            Form(
                description="JSON list of access groups for every document ([] for none). "
                "Unset: a replaced document keeps its groups; a new one gets those of the key."
            ),
        ] = None,
        wait: Annotated[
            bool, Query(description="Ingest synchronously and return the final job.")
        ] = False,
    ) -> JSONResponse:
        """Upload documents. Re-uploading a file with the same name creates a new version."""
        who.require(collection)
        rag.require_collection(collection)
        if len(files) > api.max_upload_files:
            raise InvalidInputError(f"at most {api.max_upload_files} files per request")
        try:
            meta = json.loads(metadata) if metadata else {}
        except ValueError as exc:
            raise InvalidInputError("metadata must be a JSON object") from exc
        if not isinstance(meta, dict) or not all(
            isinstance(v, str | int | float | bool) or v is None for v in meta.values()
        ):
            raise InvalidInputError("metadata must be a flat JSON object of scalar values")
        groups = _access_groups_form(access_groups, who.groups)
        limits = key_limits(who)
        sources: list[IngestionSource] = []
        for upload in files:
            data = await upload.read(api.max_upload_bytes + 1)
            if len(data) > api.max_upload_bytes:
                raise PayloadTooLargeError(
                    f"'{_safe_filename(upload.filename)}' exceeds {api.max_upload_bytes} bytes"
                )
            name = _safe_filename(upload.filename)
            sources.append(
                IngestionSource(
                    data=data,
                    filename=name,
                    source_key=name,
                    source_uri=name,
                    mime_type=upload.content_type,
                    metadata=meta,
                    access_groups=groups,
                )
            )
        size = sum(len(source.data) for source in sources)
        byte_quota = None if limits is None else limits.upload_bytes_per_day
        quotas.charge(who.name, "upload_bytes", size, byte_quota)
        job_id = uuid.uuid4().hex
        recorded = threading.Event()

        def run() -> None:
            recorded.wait()  # the "queued" record is written before the job may start
            _run_job(job_id, collection, sources, who.groups)

        try:
            future = queue.submit(job_id, size, run)
        except (QueueFullError, PayloadTooLargeError):
            quotas.refund(who.name, "upload_bytes", size, byte_quota)
            raise
        try:
            rag.store.save_job(job_id, collection, "queued", len(sources), 0, [])
        finally:
            recorded.set()
        if wait:
            await asyncio.wrap_future(future)
        job = rag.store.get_job(job_id)
        return JSONResponse(job, status_code=200 if wait else 202)

    @app.get(f"{API_PREFIX}/ingestion/{{job_id}}", response_model=IngestionJob, tags=["ingestion"])
    def ingestion_status(job_id: str, who: Caller) -> dict[str, Any]:
        job = rag.store.get_job(job_id)
        if job is None or not who.can_access(job["collection"]):
            raise NotFoundError("ingestion job not found")
        return job

    # -- retrieval and query -------------------------------------------------

    @app.post(f"{API_PREFIX}/retrieval", response_model=RetrievalResult, tags=["retrieval"])
    def retrieval(body: RetrievalBody, who: Caller) -> RetrievalResult:
        """Retrieve ranked evidence with a per-stage trace.

        No generative model is called, unless multi-step retrieval is on (``multi_step``, or the
        server default): then the model writes the follow-up queries, and the request counts
        against the key's daily query quota like ``/query``.
        """
        who.require(body.collection)
        if rag.uses_multi_step(body.multi_step):
            limits = key_limits(who)
            quotas.charge(
                who.name, "queries", 1, None if limits is None else limits.queries_per_day
            )
        return rag.retrieve(
            body.query,
            body.collection,
            top_k=body.top_k,
            mode=body.mode,
            filters=body.filters,
            rerank=body.rerank,
            candidate_k=body.candidate_k,
            access_groups=who.groups,
            multi_step=body.multi_step,
            graph=body.graph,
        )

    @app.post(
        f"{API_PREFIX}/query",
        response_model=Answer,
        tags=["query"],
        responses={
            200: {"content": {"text/event-stream": {}}, "description": "JSON answer or SSE stream"}
        },
    )
    def query(body: QueryBody, who: Caller) -> Any:
        """Answer from retrieved evidence. Citations are validated against the provided context.

        With ``stream: true`` the response is ``text/event-stream`` with ``retrieval``, ``context``,
        ``delta`` and a final ``answer`` (or ``error``) event.
        """
        who.require(body.collection)
        limits = key_limits(who)
        quotas.charge(who.name, "queries", 1, None if limits is None else limits.queries_per_day)
        options = None
        if body.temperature is not None or body.max_tokens is not None:
            cfg = settings.generation
            options = GenerationOptions(
                temperature=cfg.temperature if body.temperature is None else body.temperature,
                max_tokens=cfg.max_tokens if body.max_tokens is None else body.max_tokens,
            )
        kwargs: dict[str, Any] = {
            "top_k": body.top_k,
            "mode": body.mode,
            "filters": body.filters,
            "rerank": body.rerank,
            "budget_tokens": body.budget_tokens,
            "options": options,
            "access_groups": who.groups,
            "multi_step": body.multi_step,
            "graph": body.graph,
            "answerability_check": body.answerability_check,
        }
        if not body.stream:
            return rag.query(body.question, body.collection, **kwargs)
        if rag.generator is None:
            raise ConfigurationError("no generation provider is configured")
        rag.require_collection(body.collection)

        def events() -> Iterator[str]:
            try:
                for event in rag.stream_query(body.question, body.collection, **kwargs):
                    data = (
                        event.data
                        if isinstance(event.data, str)
                        else event.data.model_dump(mode="json")
                    )
                    yield f"event: {event.type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            except RagEngineError as exc:
                payload = {"code": exc.code, "message": str(exc)}
                yield f"event: error\ndata: {json.dumps(payload)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get(f"{API_PREFIX}/usage", response_model=Usage, tags=["usage"])
    def usage(who: Caller) -> Usage:
        """The caller's limits and today's usage. Quotas reset at 00:00 UTC."""
        limits = key_limits(who)
        day, used, resets = quotas.usage(who.name)
        if limits is None:
            return Usage(
                key=None,
                day=day,
                resets_at=resets,
                limits=UsageLimits(
                    rate_limit_per_minute=api.rate_limit_per_minute,
                    max_concurrent_requests=api.max_concurrent_requests_per_key,
                    queries_per_day=None,
                    upload_bytes_per_day=None,
                ),
                used=dict.fromkeys(used, 0),
            )
        own_concurrency = limits.max_concurrent_requests
        own_rate = limits.rate_limit_per_minute
        return Usage(
            key=who.name,
            day=day,
            resets_at=resets,
            limits=UsageLimits(
                rate_limit_per_minute=api.rate_limit_per_minute if own_rate is None else own_rate,
                max_concurrent_requests=(
                    api.max_concurrent_requests_per_key
                    if own_concurrency is None
                    else own_concurrency
                ),
                queries_per_day=limits.queries_per_day,
                upload_bytes_per_day=limits.upload_bytes_per_day,
            ),
            used=used,
        )

    add_evaluation_routes(
        app,
        evaluator,
        principal,
        max_upload_bytes=api.max_upload_bytes,
        max_set_items=settings.evaluation.max_set_items,
    )
    mount_ui(app, ui_dir or DEFAULT_UI_DIR, enabled=api.ui_enabled)
    app.state.engine = rag
    return app
