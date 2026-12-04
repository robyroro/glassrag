"""Every endpoint described once: the request it sends and how its response is read.

The sync and async clients execute these descriptions; neither builds requests itself.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from rag_engine.client._transport import error_from_response
from rag_engine.client._uploads import FileInput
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
    MetadataUpdateReport,
    RetrievalResult,
)
from rag_engine.evaluation.models import (
    EvalComparison,
    EvalRun,
    EvalSet,
    EvalSetCreated,
    EvalSetSummary,
)

JOB_FINAL = frozenset({"completed", "failed"})
RUN_FINAL = frozenset({"completed", "failed", "cancelled", "interrupted"})
LIST_LIMIT = 500
RESULTS_LIMIT = 200


@dataclass(frozen=True)
class Operation[T]:
    method: str
    path: str  # below /api/v1
    parse: Callable[[httpx.Response], T]
    params: Mapping[str, Any] | None = None
    json: Any = None
    data: Mapping[str, Any] | None = None
    uploads: tuple[tuple[str, FileInput], ...] = ()
    ok_statuses: frozenset[int] = frozenset()
    retry: bool = False  # only idempotent reads are retried


def finish[T](op: Operation[T], response: httpx.Response, request_id: str) -> T:
    if response.is_error and response.status_code not in op.ok_statuses:
        raise error_from_response(response, request_id)
    return op.parse(response)


def model[M: BaseModel](cls: type[M]) -> Callable[[httpx.Response], M]:
    """Parse the body into ``cls``, ignoring fields a newer server may have added."""

    def parse(response: httpx.Response) -> M:
        return cls.model_validate(response.json(), extra="ignore")

    return parse


def nothing(response: httpx.Response) -> None:
    return None


def raw_json(response: httpx.Response) -> dict[str, Any]:
    value: dict[str, Any] = response.json()
    return value


def chunk_items(response: httpx.Response) -> list[DocumentChunk]:
    return [DocumentChunk.model_validate(item, extra="ignore") for item in response.json()["items"]]


def compact(**options: Any) -> dict[str, Any]:
    """Drop options left as None, so the server's configuration applies."""
    return {key: value for key, value in options.items() if value is not None}


def _seg(value: str) -> str:
    return quote(value, safe="")


def _get[T](
    path: str, parse: Callable[[httpx.Response], T], params: Mapping[str, Any] | None = None
) -> Operation[T]:
    return Operation("GET", path, parse, params=params, retry=True)


def _in(collection: str, rest: str) -> str:
    return f"/collections/{_seg(collection)}{rest}"


# -- health and models ------------------------------------------------------


def health() -> Operation[Health]:
    return _get("/health", model(Health))


def ready() -> Operation[Readiness]:
    # Unavailable stores answer 503 with the same body: a result, not an error, never retried.
    return Operation("GET", "/health/ready", model(Readiness), ok_statuses=frozenset({503}))


def models() -> Operation[ModelInfo]:
    return _get("/models", model(ModelInfo))


def usage() -> Operation[Usage]:
    return _get("/usage", model(Usage))


def metrics() -> Operation[dict[str, Any]]:
    return _get("/metrics", raw_json)


# -- collections and documents ---------------------------------------------


def list_collections(limit: int, offset: int) -> Operation[Page[CollectionInfo]]:
    return _get("/collections", model(Page[CollectionInfo]), {"limit": limit, "offset": offset})


def get_collection(name: str) -> Operation[CollectionInfo]:
    return _get(f"/collections/{_seg(name)}", model(CollectionInfo))


def create_collection(name: str) -> Operation[CollectionInfo]:
    return Operation("POST", "/collections", model(CollectionInfo), json={"name": name})


def delete_collection(name: str) -> Operation[None]:
    return Operation("DELETE", f"/collections/{_seg(name)}", nothing)


def list_documents(
    collection: str, limit: int, offset: int, query: str | None = None
) -> Operation[Page[Document]]:
    params = compact(limit=limit, offset=offset, q=query or None)
    return _get(_in(collection, "/documents"), model(Page[Document]), params)


def get_document(collection: str, document_id: str) -> Operation[Document]:
    return _get(_in(collection, f"/documents/{_seg(document_id)}"), model(Document))


def list_chunks(collection: str, document_id: str) -> Operation[list[DocumentChunk]]:
    return _get(_in(collection, f"/documents/{_seg(document_id)}/chunks"), chunk_items)


def delete_document(collection: str, document_id: str) -> Operation[DeletedDocument]:
    return Operation(
        "DELETE", _in(collection, f"/documents/{_seg(document_id)}"), model(DeletedDocument)
    )


def _patch_body(set_values: Metadata | None, remove: Sequence[str] | None) -> dict[str, Any]:
    return {"set": dict(set_values or {}), "remove": list(remove or [])}


def update_document_metadata(
    collection: str, document_id: str, set_values: Metadata | None, remove: Sequence[str] | None
) -> Operation[Document]:
    return Operation(
        "PATCH",
        _in(collection, f"/documents/{_seg(document_id)}"),
        model(Document),
        json=_patch_body(set_values, remove),
    )


def update_documents_metadata(
    collection: str,
    document_ids: Sequence[str],
    set_values: Metadata | None,
    remove: Sequence[str] | None,
) -> Operation[MetadataUpdateReport]:
    return Operation(
        "PATCH",
        _in(collection, "/documents"),
        model(MetadataUpdateReport),
        json={"document_ids": list(document_ids), **_patch_body(set_values, remove)},
    )


def set_access_groups(
    collection: str, document_id: str, groups: Sequence[str]
) -> Operation[Document]:
    if isinstance(groups, str):
        raise TypeError("groups must be a list of group names, not a string")
    return Operation(
        "PUT",
        _in(collection, f"/documents/{_seg(document_id)}/access"),
        model(Document),
        json={"access_groups": list(groups)},
    )


def delete_documents(collection: str, document_ids: Sequence[str]) -> Operation[BulkDeleteReport]:
    return Operation(
        "POST",
        _in(collection, "/documents/delete"),
        model(BulkDeleteReport),
        json={"document_ids": list(document_ids)},
    )


# -- ingestion ---------------------------------------------------------------


def upload(
    collection: str,
    files: Sequence[FileInput],
    metadata: Mapping[str, Any] | None,
    *,
    wait: bool,
    access_groups: Sequence[str] | None = None,
) -> Operation[IngestionJob]:
    if not files:
        raise ValueError("give at least one file to upload")
    if isinstance(access_groups, str):
        raise TypeError("access_groups must be a list of group names, not a string")
    data: dict[str, Any] = {"collection": collection}
    if metadata is not None:
        data["metadata"] = json.dumps(dict(metadata))
    if access_groups is not None:
        data["access_groups"] = json.dumps(list(access_groups))
    return Operation(
        "POST",
        "/ingestion",
        model(IngestionJob),
        params={"wait": "true"} if wait else None,
        data=data,
        uploads=tuple(("files", file) for file in files),
    )


def ingestion_job(job_id: str) -> Operation[IngestionJob]:
    return _get(f"/ingestion/{_seg(job_id)}", model(IngestionJob))


# -- retrieval and query ------------------------------------------------------


def retrieve(query: str, collection: str, options: Mapping[str, Any]) -> Operation[RetrievalResult]:
    body = compact(query=query, collection=collection, **options)
    return Operation("POST", "/retrieval", model(RetrievalResult), json=body)


def query_body(
    question: str, collection: str, options: Mapping[str, Any], *, stream: bool
) -> dict[str, Any]:
    return {**compact(question=question, collection=collection, **options), "stream": stream}


def query(question: str, collection: str, options: Mapping[str, Any]) -> Operation[Answer]:
    body = query_body(question, collection, options, stream=False)
    return Operation("POST", "/query", model(Answer), json=body)


# -- evaluation --------------------------------------------------------------


def upload_set(
    collection: str, name: str, file: FileInput, description: str | None
) -> Operation[EvalSetCreated]:
    return Operation(
        "POST",
        _in(collection, "/eval-sets"),
        model(EvalSetCreated),
        data=compact(name=name, description=description),
        uploads=(("file", file),),
    )


def list_sets(collection: str, limit: int, offset: int) -> Operation[Page[EvalSetSummary]]:
    return _get(
        _in(collection, "/eval-sets"),
        model(Page[EvalSetSummary]),
        {"limit": limit, "offset": offset},
    )


def get_set(collection: str, set_id: str) -> Operation[EvalSet]:
    return _get(_in(collection, f"/eval-sets/{_seg(set_id)}"), model(EvalSet))


def delete_set(collection: str, set_id: str) -> Operation[None]:
    return Operation("DELETE", _in(collection, f"/eval-sets/{_seg(set_id)}"), nothing)


def start_run(collection: str, set_id: str, params: Mapping[str, Any]) -> Operation[EvalRun]:
    return Operation(
        "POST",
        _in(collection, f"/eval-sets/{_seg(set_id)}/runs"),
        model(EvalRun),
        json=dict(params),
    )


def list_runs(collection: str, set_id: str, limit: int, offset: int) -> Operation[Page[EvalRun]]:
    return _get(
        _in(collection, f"/eval-sets/{_seg(set_id)}/runs"),
        model(Page[EvalRun]),
        {"limit": limit, "offset": offset},
    )


def get_run(collection: str, run_id: str) -> Operation[EvalRun]:
    return _get(_in(collection, f"/eval-runs/{_seg(run_id)}"), model(EvalRun))


def cancel_run(collection: str, run_id: str) -> Operation[EvalRun]:
    return Operation("POST", _in(collection, f"/eval-runs/{_seg(run_id)}/cancel"), model(EvalRun))


def delete_run(collection: str, run_id: str) -> Operation[None]:
    return Operation("DELETE", _in(collection, f"/eval-runs/{_seg(run_id)}"), nothing)


def results(
    collection: str, run_id: str, sort: str, errors_only: bool, limit: int, offset: int
) -> Operation[ResultPage]:
    params: dict[str, Any] = {"limit": limit, "offset": offset, "sort": sort}
    if errors_only:
        params["filter"] = "errors"
    return _get(_in(collection, f"/eval-runs/{_seg(run_id)}/results"), model(ResultPage), params)


def compare(
    collection: str, base: str, candidate: str, metric: str | None
) -> Operation[EvalComparison]:
    params = compact(base=base, candidate=candidate, metric=metric)
    return _get(_in(collection, "/eval-runs/compare"), model(EvalComparison), params)
