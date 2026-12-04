"""Evaluation endpoints: stored sets, runs against the live collection, results, comparison.

All routes live under ``/api/v1/collections/{name}`` and need access to that collection.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, File, Form, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from rag_engine.api.schemas import (
    ErrorResponse,
    EvalResultPage,
    EvalRunPage,
    EvalSetDetail,
    EvalSetPage,
)
from rag_engine.api.security import Principal
from rag_engine.core.errors import PayloadTooLargeError
from rag_engine.evaluation.live import LiveEvaluator
from rag_engine.evaluation.models import EvalComparison, EvalRun, EvalSetCreated, RunParams
from rag_engine.evaluation.sets import parse_eval_set

_BASE = "/api/v1/collections/{name}"


def _page(items: list[Any], limit: int, offset: int) -> dict[str, Any]:
    next_offset = offset + limit if len(items) == limit else None
    return {"items": items, "limit": limit, "offset": offset, "next_offset": next_offset}


def add_evaluation_routes(
    app: FastAPI,
    evaluator: LiveEvaluator,
    principal: Callable[..., Principal],
    *,
    max_upload_bytes: int,
    max_set_items: int,
) -> None:
    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias
    Limit = Annotated[int, Query(ge=1, le=500)]  # noqa: N806 - a type alias
    Offset = Annotated[int, Query(ge=0)]  # noqa: N806 - a type alias

    @app.post(
        f"{_BASE}/eval-sets",
        response_model=EvalSetCreated,
        response_model_exclude_unset=True,
        status_code=201,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}, 413: {"model": ErrorResponse}},
    )
    async def create_eval_set(
        name: str,
        who: Caller,
        file: Annotated[UploadFile, File(description="Questions as JSONL or CSV.")],
        set_name: Annotated[str, Form(alias="name", min_length=1, max_length=100)],
        description: Annotated[str | None, Form(max_length=1000)] = None,
    ) -> dict[str, Any]:
        """Upload an evaluation set. Sets are immutable: upload a new set to change one."""
        who.require(name, whole_collection=True)
        evaluator.engine.require_collection(name)
        data = await file.read(max_upload_bytes + 1)
        if len(data) > max_upload_bytes:
            raise PayloadTooLargeError(f"the file exceeds {max_upload_bytes} bytes")
        # Parsing is CPU-bound; keep it off the event loop.
        items = await run_in_threadpool(
            parse_eval_set, data, file.filename, file.content_type, max_items=max_set_items
        )
        # One store query per relevant key: also off the event loop.
        return await run_in_threadpool(evaluator.create_set, name, set_name, description, items)

    @app.get(
        f"{_BASE}/eval-sets",
        response_model=EvalSetPage,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def list_eval_sets(
        name: str, who: Caller, limit: Limit = 100, offset: Offset = 0
    ) -> dict[str, Any]:
        """Sets of the collection, newest first, each with its latest run."""
        who.require(name, whole_collection=True)
        return _page(evaluator.list_sets(name, limit, offset), limit, offset)

    @app.get(
        f"{_BASE}/eval-sets/{{set_id}}",
        response_model=EvalSetDetail,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def get_eval_set(name: str, set_id: str, who: Caller) -> dict[str, Any]:
        who.require(name, whole_collection=True)
        eval_set = evaluator.require_set(name, set_id)
        runs = evaluator.list_runs(name, set_id, 1, 0)
        return eval_set | {"latest_run": runs[0] if runs else None}

    @app.delete(
        f"{_BASE}/eval-sets/{{set_id}}",
        status_code=204,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}},
    )
    def delete_eval_set(name: str, set_id: str, who: Caller) -> Response:
        """Delete a set with its runs. Refused while one of its runs is in progress."""
        who.require(name, whole_collection=True)
        evaluator.delete_set(name, set_id)
        return Response(status_code=204)

    @app.post(
        f"{_BASE}/eval-sets/{{set_id}}/runs",
        response_model=EvalRun,
        response_model_exclude_unset=True,
        status_code=202,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def start_eval_run(
        name: str,
        set_id: str,
        who: Caller,
        body: RunParams | None = None,
    ) -> dict[str, Any]:
        """Start a run against the collection as it is now. One run at a time per server."""
        who.require(name, whole_collection=True)
        run = evaluator.start(name, set_id, body or RunParams())
        evaluator.launch(run["id"])
        return run

    @app.get(
        f"{_BASE}/eval-sets/{{set_id}}/runs",
        response_model=EvalRunPage,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def list_eval_runs(
        name: str, set_id: str, who: Caller, limit: Limit = 100, offset: Offset = 0
    ) -> dict[str, Any]:
        who.require(name, whole_collection=True)
        return _page(evaluator.list_runs(name, set_id, limit, offset), limit, offset)

    # Registered before /eval-runs/{run_id} so that "compare" is not read as a run ID.
    @app.get(
        f"{_BASE}/eval-runs/compare",
        response_model=EvalComparison,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def compare_eval_runs(
        name: str,
        who: Caller,
        base: Annotated[str, Query()],
        candidate: Annotated[str, Query()],
        metric: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Compare two finished runs of one set, question by question."""
        who.require(name, whole_collection=True)
        return evaluator.compare(name, base, candidate, metric)

    @app.get(
        f"{_BASE}/eval-runs/{{run_id}}",
        response_model=EvalRun,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def get_eval_run(name: str, run_id: str, who: Caller) -> dict[str, Any]:
        who.require(name, whole_collection=True)
        return evaluator.require_run(name, run_id)

    @app.get(
        f"{_BASE}/eval-runs/{{run_id}}/results",
        response_model=EvalResultPage,
        response_model_exclude_unset=True,
        tags=["evaluation"],
    )
    def list_eval_results(
        name: str,
        run_id: str,
        who: Caller,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Offset = 0,
        sort: Annotated[str, Query(max_length=64)] = "position",
        filter_: Annotated[Literal["errors"] | None, Query(alias="filter")] = None,
    ) -> dict[str, Any]:
        """Per-question results; ``sort`` by a metric puts the weakest first and errors last."""
        who.require(name, whole_collection=True)
        items, total = evaluator.results_page(
            name,
            run_id,
            limit=limit,
            offset=offset,
            sort=sort,
            errors_only=filter_ == "errors",
        )
        end = offset + limit
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "next_offset": end if end < total else None,
            "total": total,
        }

    @app.post(
        f"{_BASE}/eval-runs/{{run_id}}/cancel",
        response_model=EvalRun,
        response_model_exclude_unset=True,
        status_code=202,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}},
    )
    def cancel_eval_run(name: str, run_id: str, who: Caller) -> dict[str, Any]:
        """Stop a run after the question in progress; its results so far are kept."""
        who.require(name, whole_collection=True)
        return evaluator.cancel(name, run_id)

    @app.delete(
        f"{_BASE}/eval-runs/{{run_id}}",
        status_code=204,
        tags=["evaluation"],
        responses={409: {"model": ErrorResponse}},
    )
    def delete_eval_run(name: str, run_id: str, who: Caller) -> Response:
        who.require(name, whole_collection=True)
        evaluator.delete_run(name, run_id)
        return Response(status_code=204)
