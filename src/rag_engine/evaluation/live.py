"""Live evaluation: run a stored set against a collection as it is now.

Runs are background jobs persisted in SQLite. Questions are processed in order; each result is
stored as soon as it exists, so a restart loses at most the question in progress. Only one run
is queued or running at a time.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any

from rag_engine import __version__
from rag_engine.core.errors import (
    ConfigurationError,
    ConflictError,
    DocumentNotFoundError,
    InvalidInputError,
    NotFoundError,
    RagEngineError,
)
from rag_engine.core.models import (
    GenerationOptions,
    RetrievalResult,
    utc_now,
)
from rag_engine.evaluation.aggregate import aggregate_results
from rag_engine.evaluation.answers import answer_record
from rag_engine.evaluation.compare import (
    available_metrics,
    compare_runs,
    is_question_metric,
    question_value,
)
from rag_engine.evaluation.metrics import retrieval_metrics
from rag_engine.evaluation.models import EvalItem, RunParams
from rag_engine.evaluation.sets import relevant_keys

if TYPE_CHECKING:
    from rag_engine.engine import RAGEngine
    from rag_engine.storage.metadata import MetadataStore

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "running")
MAX_RETRIEVAL_DEPTH = 200  # RetrievalRequest.top_k is at most 200


def _sort_key(result: dict[str, Any], metric: str) -> tuple[int, float, int]:
    if "error" in result:
        return (2, 0.0, result["position"])
    value = question_value(result, metric)
    return (1, 0.0, result["position"]) if value is None else (0, value, result["position"])


class LiveEvaluator:
    """Runs evaluation sets against live collections, one run at a time."""

    def __init__(self, engine: RAGEngine) -> None:
        self.engine = engine
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._threads: set[threading.Thread] = set()

    @property
    def _store(self) -> MetadataStore:
        return self.engine.store

    # -- sets ----------------------------------------------------------------

    def create_set(
        self, collection: str, name: str, description: str | None, items: list[EvalItem]
    ) -> dict[str, Any]:
        self.engine.require_collection(collection)
        name = name.strip()
        if not name:
            raise InvalidInputError("the set name must not be blank")
        set_id = uuid.uuid4().hex
        self._store.create_eval_set(
            {
                "id": set_id,
                "collection": collection,
                "name": name,
                "description": description,
                "items": [item.model_dump() for item in items],
                "created_at": utc_now().isoformat(),
            }
        )
        missing = [
            {"source_key": key, "item_ids": ids}
            for key, ids in relevant_keys(items).items()
            if self._store.find_document_by_source(collection, key) is None
        ]
        summary = self.require_set(collection, set_id, with_items=False)
        return summary | {"latest_run": None, "missing_documents": missing}

    def require_set(
        self, collection: str, set_id: str, *, with_items: bool = True
    ) -> dict[str, Any]:
        self.engine.require_collection(collection)
        found = self._store.get_eval_set(collection, set_id, with_items=with_items)
        if found is None:
            raise NotFoundError("evaluation set not found")
        return found

    def list_sets(self, collection: str, limit: int, offset: int) -> list[dict[str, Any]]:
        self.engine.require_collection(collection)
        sets = self._store.list_eval_sets(collection, limit, offset)
        latest = self._store.latest_eval_runs([eval_set["id"] for eval_set in sets])
        for eval_set in sets:
            eval_set["latest_run"] = latest.get(eval_set["id"])
        return sets

    def delete_set(self, collection: str, set_id: str) -> None:
        self.engine.require_collection(collection)
        if not self._store.delete_eval_set(collection, set_id):
            raise NotFoundError("evaluation set not found")

    # -- runs ----------------------------------------------------------------

    def require_run(self, collection: str, run_id: str) -> dict[str, Any]:
        self.engine.require_collection(collection)
        run = self._store.get_eval_run(run_id, collection)
        if run is None:
            raise NotFoundError("evaluation run not found")
        return run

    def list_runs(
        self, collection: str, set_id: str, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        self.require_set(collection, set_id, with_items=False)
        return self._store.list_eval_runs(set_id, limit, offset)

    def start(self, collection: str, set_id: str, params: RunParams) -> dict[str, Any]:
        """Queue a run. The caller then runs it with :meth:`launch` (or :meth:`execute`)."""
        if self._stopping.is_set():
            raise ConflictError("the server is shutting down")
        eval_set = self.require_set(collection, set_id, with_items=False)
        if params.answers and self.engine.generator is None:
            raise ConfigurationError(
                "no generation provider is configured; run without answers or configure "
                "[generation]"
            )
        run_id = uuid.uuid4().hex
        self._store.create_eval_run(
            {
                "id": run_id,
                "set_id": set_id,
                "collection": collection,
                "params": params.model_dump(mode="json"),
                "total": eval_set["item_count"],
                "created_at": utc_now().isoformat(),
            }
        )
        return self.require_run(collection, run_id)

    def cancel(self, collection: str, run_id: str) -> dict[str, Any]:
        run = self.require_run(collection, run_id)
        if run["status"] not in ACTIVE:
            raise ConflictError("the run has already ended")
        with self._lock:
            self._cancelled.add(run_id)
        return run

    def delete_run(self, collection: str, run_id: str) -> None:
        self.engine.require_collection(collection)
        if not self._store.delete_eval_run(run_id, collection):
            raise NotFoundError("evaluation run not found")

    def results(
        self,
        collection: str,
        run_id: str,
        *,
        sort: str = "position",
        errors_only: bool = False,
    ) -> list[dict[str, Any]]:
        self.require_run(collection, run_id)
        if sort != "position" and not is_question_metric(sort):
            raise InvalidInputError(
                f"cannot sort by '{sort}'; use position or a per-question metric such as ndcg@10"
            )
        results = self._store.list_eval_results(run_id)
        if sort != "position" and sort not in available_metrics(results):
            listing = ", ".join(sorted(available_metrics(results))) or "none"
            raise InvalidInputError(
                f"metric '{sort}' is not available in this run; available: {listing}"
            )
        if errors_only:
            results = [r for r in results if "error" in r]
        if sort != "position":
            results.sort(key=lambda r: _sort_key(r, sort))
        return results

    def results_page(
        self,
        collection: str,
        run_id: str,
        *,
        limit: int,
        offset: int,
        sort: str = "position",
        errors_only: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of results and the number of results that match.

        Position order without a filter is paged in SQL; sorting by a metric or keeping only
        errors needs every result, so those go through :meth:`results`.
        """
        if sort == "position" and not errors_only:
            self.require_run(collection, run_id)
            page = self._store.list_eval_results(run_id, limit, offset)
            return page, self._store.count_eval_results(run_id)
        results = self.results(collection, run_id, sort=sort, errors_only=errors_only)
        return results[offset : offset + limit], len(results)

    def compare(
        self, collection: str, base_id: str, candidate_id: str, metric: str | None
    ) -> dict[str, Any]:
        base = self.require_run(collection, base_id)
        candidate = self.require_run(collection, candidate_id)
        eval_set = self.require_set(collection, base["set_id"])
        return compare_runs(
            base,
            candidate,
            self._store.list_eval_results(base_id),
            self._store.list_eval_results(candidate_id),
            eval_set["items"],
            metric,
        )

    def recover(self) -> int:
        """Mark runs a previous process left queued or running as interrupted.

        Call it only at startup, before any run executes in this process. Runs another live
        process owns (a shared PostgreSQL store) are left alone. Returns the number of runs it
        finished.
        """
        interrupted = 0
        for run_id in self._store.unfinished_eval_runs():
            # With a shared store, another live process may be executing the run.
            if not self._store.claim_eval_run(run_id):
                continue
            run = self._store.get_eval_run(run_id)
            if run is None:
                continue
            aggregates = aggregate_results(
                self._store.list_eval_results(run_id),
                answers=bool(run["params"].get("answers")),
                partial=True,
            )
            if self._store.finish_eval_run(
                run_id, "interrupted", aggregates, None, utc_now().isoformat()
            ):
                interrupted += 1
        return interrupted

    # -- execution -----------------------------------------------------------

    def launch(self, run_id: str) -> None:
        """Run :meth:`execute` on a thread this evaluator owns, so :meth:`shutdown` can stop it."""

        def work() -> None:
            try:
                self.execute(run_id)
            finally:
                with self._lock:
                    self._threads.discard(thread)

        thread = threading.Thread(target=work, name=f"rag-engine-eval-{run_id[:8]}", daemon=True)
        with self._lock:
            self._threads.add(thread)
        thread.start()

    def shutdown(self, timeout: float = 10.0) -> None:
        """Stop launched runs after their current question and wait up to ``timeout`` seconds.

        A stopped run ends as ``interrupted`` with its results so far. A run still busy after the
        timeout is abandoned (its thread is a daemon); :meth:`recover` marks it interrupted at the
        next start.
        """
        self._stopping.set()
        with self._lock:
            threads = list(self._threads)
        deadline = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads):
            logger.warning("an evaluation run did not stop within %.0f s; abandoning it", timeout)

    def execute(self, run_id: str) -> None:
        """Process a queued run to its end. Meant for a background thread.

        A question that raises a RagEngineError is recorded and the run continues. Any other
        exception is treated as a bug and ends the run as failed.
        """
        try:
            self._execute(run_id)
        except Exception:
            logger.exception("evaluation run %s failed", run_id)
            try:
                self._fail(
                    run_id,
                    {
                        "code": "internal_error",
                        "message": "the evaluation stopped unexpectedly; see the server log",
                    },
                )
            except Exception:
                logger.exception("could not mark evaluation run %s failed", run_id)
        finally:
            with self._lock:
                self._cancelled.discard(run_id)

    def _fail(self, run_id: str, error: dict[str, Any]) -> None:
        run = self._store.get_eval_run(run_id)
        if run is None:
            return
        aggregates = aggregate_results(
            self._store.list_eval_results(run_id),
            answers=bool(run["params"].get("answers")),
            partial=True,
        )
        self._store.finish_eval_run(run_id, "failed", aggregates, error, utc_now().isoformat())

    def _cancel_requested(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._cancelled

    def _execute(self, run_id: str) -> None:
        store = self._store
        run = store.get_eval_run(run_id)
        if run is None:
            return
        params = RunParams.model_validate(run["params"])
        if run["status"] != "queued":
            return
        collection = run["collection"]
        eval_set = store.get_eval_set(collection, run["set_id"])
        if eval_set is None:
            self._fail(
                run_id, {"code": "not_found", "message": "the evaluation set no longer exists"}
            )
            return
        if not store.start_eval_run(
            run_id, self.snapshot(collection, params), utc_now().isoformat()
        ):
            return
        items = [EvalItem.model_validate(item) for item in eval_set["items"]]
        missing = {
            key
            for key in relevant_keys(items)
            if store.find_document_by_source(collection, key) is None
        }
        documents: dict[str, tuple[str, str] | None] = {}
        status = "completed"
        errors = 0
        last_error: dict[str, Any] | None = None
        for position, item in enumerate(items):
            if self._stopping.is_set():
                status = "interrupted"
                break
            if self._cancel_requested(run_id):
                status = "cancelled"
                break
            result = self._evaluate(collection, params, item, position, missing, documents)
            if "error" in result:
                errors += 1
                last_error = result["error"]
            if not store.add_eval_result(run_id, position, item.id, result, errors=errors):
                return  # the run was deleted or already finished
        results = store.list_eval_results(run_id)
        error = None
        if status == "completed" and results and errors == len(results):
            status, error = "failed", last_error
        store.finish_eval_run(
            run_id,
            status,
            aggregate_results(
                results, answers=params.answers, partial=status in ("cancelled", "interrupted")
            ),
            error,
            utc_now().isoformat(),
        )

    def snapshot(self, collection: str, params: RunParams) -> dict[str, Any]:
        """What the run is measured against: the collection's state and the models in use."""
        engine = self.engine
        store = self._store
        info = engine.get_collection(collection)
        generator = engine.generator if params.answers else None
        return {
            "collection_revision": store.collection_revision(collection),
            "documents": info.document_count,
            "chunks": info.chunk_count,
            "embedding": {"provider": engine.embedder.provider, "model": engine.embedder.model},
            "reranker": engine.reranker.model if engine.reranker else None,
            "generation": {"provider": generator.provider, "model": generator.model}
            if generator
            else None,
            "rag_engine": __version__,
        }

    def _depth(self, params: RunParams) -> int:
        candidate_k = params.candidate_k or self.engine.settings.retrieval.candidate_k
        return max(1, min(3 * max(params.k_values), candidate_k, MAX_RETRIEVAL_DEPTH))

    def _options(self, params: RunParams) -> GenerationOptions | None:
        if params.temperature is None and params.max_tokens is None:
            return None
        cfg = self.engine.settings.generation
        return GenerationOptions(
            temperature=cfg.temperature if params.temperature is None else params.temperature,
            max_tokens=cfg.max_tokens if params.max_tokens is None else params.max_tokens,
        )

    def _source(
        self, collection: str, document_id: str, cache: dict[str, tuple[str, str] | None]
    ) -> tuple[str, str] | None:
        if document_id in cache:
            return cache[document_id]
        try:
            document = self._store.get_document(collection, document_id)
        except DocumentNotFoundError:
            return None  # not cached: the document may be ingested again during the run
        cache[document_id] = (document.source_key, document.title)
        return cache[document_id]

    def _source_key(
        self, collection: str, document_id: str, cache: dict[str, tuple[str, str] | None]
    ) -> str | None:
        source = self._source(collection, document_id, cache)
        return source[0] if source else None

    def _rank(
        self,
        collection: str,
        retrieval: RetrievalResult,
        limit: int,
        cache: dict[str, tuple[str, str] | None],
    ) -> list[dict[str, Any]]:
        """Map chunk hits to documents; each document's first (best) hit wins."""
        ranked: list[dict[str, Any]] = []
        seen: set[str] = set()
        for hit in retrieval.hits:
            document_id = hit.chunk.metadata.document_id
            if document_id in seen:
                continue
            seen.add(document_id)
            source = self._source(collection, document_id, cache)
            if source is None:
                continue
            ranked.append(
                {
                    "source_key": source[0],
                    "document_id": document_id,
                    "title": source[1],
                    "score": hit.score,
                    "score_kind": hit.score_kind,
                }
            )
            if len(ranked) == limit:
                break
        return ranked

    def _evaluate(
        self,
        collection: str,
        params: RunParams,
        item: EvalItem,
        position: int,
        missing: set[str],
        cache: dict[str, tuple[str, str] | None],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"position": position, "item_id": item.id}
        try:
            retrieval = self.engine.retrieve(
                item.question,
                collection,
                top_k=self._depth(params),
                mode=params.mode,
                filters=params.filters,
                rerank=params.rerank,
                candidate_k=params.candidate_k,
            )
            ranked = self._rank(collection, retrieval, max(params.k_values), cache)
            keys = [document["source_key"] for document in ranked]
            result["ranked_documents"] = ranked
            result["metrics"] = (
                retrieval_metrics(keys, item.relevant, params.k_values) if item.relevant else None
            )
            result["first_relevant_rank"] = next(
                (rank for rank, key in enumerate(keys, start=1) if key in item.relevant), None
            )
            result["retrieval_latency_ms"] = retrieval.trace.total_latency_ms
            result["stage_latency_ms"] = {s.name: s.latency_ms for s in retrieval.trace.stages}
            result["missing_documents"] = sorted(key for key in item.relevant if key in missing)
            if params.answers:
                answer = self.engine.query(
                    item.question,
                    collection,
                    top_k=params.top_k,
                    mode=params.mode,
                    filters=params.filters,
                    rerank=params.rerank,
                    budget_tokens=params.budget_tokens,
                    options=self._options(params),
                )
                record = answer_record(answer, answerable=item.answerable, references=item.answers)
                record["citations"] = [
                    {
                        "marker": citation.marker,
                        "source_key": self._source_key(collection, citation.document_id, cache),
                        "chunk_id": citation.chunk_id,
                        "lexical_support": citation.lexical_support,
                        "entailment": citation.entailment,
                        "entailed": citation.entailed,
                    }
                    for citation in answer.citations
                ]
                result["answer"] = record
        except RagEngineError as exc:
            return {
                "position": position,
                "item_id": item.id,
                "error": {"code": exc.code, "message": str(exc)},
            }
        return result
