"""The retrieval pipeline: query processing → dense/sparse → fusion → reranking → hydration.

Each stage is timed and recorded in a :class:`RetrievalTrace` so developers can see exactly which
strategy contributed which candidates and where latency was spent.
"""

from __future__ import annotations

import contextvars
import logging
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future

from rag_engine.chunking.builder import index_text
from rag_engine.config import RerankingSettings, RetrievalSettings
from rag_engine.core.errors import ProviderError
from rag_engine.core.models import (
    Candidate,
    DocumentChunk,
    MetadataFilter,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
    can_read,
)
from rag_engine.core.protocols import Reranker
from rag_engine.observability.telemetry import NOOP, Telemetry
from rag_engine.retrieval.fusion import convex_combination, reciprocal_rank_fusion
from rag_engine.retrieval.query import QueryProcessor
from rag_engine.retrieval.retrievers import BM25Retriever, DenseRetriever
from rag_engine.retrieval.routing import QueryRouter, adaptive_cut, relevance_signal
from rag_engine.storage.metadata import MetadataStore

logger = logging.getLogger(__name__)
_HYDRATION_MARGIN = 20


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 3)


class RetrievalPipeline:
    def __init__(
        self,
        *,
        store: MetadataStore,
        sparse: BM25Retriever,
        dense: DenseRetriever,
        reranker: Reranker | None,
        settings: RetrievalSettings,
        rerank_settings: RerankingSettings,
        executor: Executor,
        contextual_headers: bool,
        query_processor: QueryProcessor | None = None,
        telemetry: Telemetry = NOOP,
    ) -> None:
        self._store = store
        self._sparse = sparse
        self._dense = dense
        self._reranker = reranker
        self._settings = settings
        self._rerank_settings = rerank_settings
        self._executor = executor
        self._contextual_headers = contextual_headers
        self._queries = query_processor or QueryProcessor()
        self._telemetry = telemetry

    def _timed[T](self, stage: str, fn: Callable[[], T]) -> tuple[T, float]:
        """Run one stage inside its own span; returns the result and its latency in ms."""
        with self._telemetry.span(f"rag.retrieve.{stage}") as span:
            start = time.perf_counter()
            result = fn()
            latency = _ms(start)
            if isinstance(result, list):
                span.set("rag.candidates", len(result))
        return result, latency

    @property
    def has_reranker(self) -> bool:
        return self._reranker is not None

    def retrieve(self, request: RetrievalRequest) -> RetrievalResult:
        started = time.perf_counter()
        warnings: list[str] = []
        stages: list[StageTrace] = []

        processed, latency = self._timed(
            "query_processing", lambda: self._queries.process(request.query)
        )
        stages.append(
            StageTrace(
                name="query_processing",
                latency_ms=latency,
                detail={"applied": list(processed.applied)},
            )
        )
        query = processed.text

        mode = request.mode or self._settings.mode
        if mode is RetrievalMode.AUTO:
            routing = self._settings.routing
            router = QueryRouter(
                lookup_max_words=routing.lookup_max_words,
                long_query_words=routing.long_query_words,
            )
            decision, latency = self._timed("routing", lambda: router.route(query))
            mode = decision.mode
            stages.append(
                StageTrace(
                    name="routing",
                    latency_ms=latency,
                    detail={
                        "requested": "auto",
                        "chosen": decision.mode.value,
                        "reason": decision.reason,
                        **decision.features,
                    },
                )
            )
        top_k = request.top_k or self._settings.top_k
        candidate_k = max(request.candidate_k or self._settings.candidate_k, top_k)
        collection = request.collection
        filters = request.filters
        access = request.access_groups

        stage_scores: dict[str, dict[str, float]] = {}
        ranked: list[Candidate]
        score_kind: str

        if mode is RetrievalMode.DENSE:
            dense = self._dense
            ranked, latency = self._timed(
                "dense", lambda: dense.retrieve(query, collection, candidate_k, filters, access)
            )
            stages.append(self._stage("dense", latency, dense.score_kind, ranked))
            stage_scores["dense"] = {c.chunk_id: c.score for c in ranked}
            score_kind = dense.score_kind
        elif mode is RetrievalMode.SPARSE:
            ranked, latency = self._timed(
                "sparse",
                lambda: self._sparse.retrieve(query, collection, candidate_k, filters, access),
            )
            stages.append(self._stage("sparse", latency, self._sparse.score_kind, ranked))
            stage_scores["sparse"] = {c.chunk_id: c.score for c in ranked}
            score_kind = self._sparse.score_kind
        else:
            ranked, score_kind = self._hybrid(
                query, collection, candidate_k, filters, access, stages, stage_scores, warnings
            )

        use_reranker = request.rerank if request.rerank is not None else self._reranker is not None
        hydrate_n = (
            max(top_k, self._rerank_settings.depth) if use_reranker else top_k
        ) + _HYDRATION_MARGIN
        chunks = self._store.get_chunks(collection, [c.chunk_id for c in ranked[:hydrate_n]])
        missing = [c.chunk_id for c in ranked[:hydrate_n] if c.chunk_id not in chunks]
        if missing:
            # Vectors without a chunk row are orphans from an interrupted write; never return them.
            logger.warning(
                "ignoring %d candidates without stored chunks in '%s'", len(missing), collection
            )
            warnings.append(
                f"ignored {len(missing)} candidates with no stored chunk (index inconsistency)"
            )
            ranked = [c for i, c in enumerate(ranked) if i >= hydrate_n or c.chunk_id in chunks]
        if access is not None and chunks:
            # The retrievers filter already; this catches a vector payload left stale by an
            # interrupted access change, so a chunk is returned only if its document is visible.
            documents = self._store.documents_by_ids(
                collection, list({chunk.metadata.document_id for chunk in chunks.values()})
            )
            hidden = {
                chunk_id
                for chunk_id, chunk in chunks.items()
                if (document := documents.get(chunk.metadata.document_id)) is None
                or not can_read(document.access_groups, access)
            }
            if hidden:
                logger.warning(
                    "dropping %d candidates the caller may not see in '%s'", len(hidden), collection
                )
                chunks = {k: v for k, v in chunks.items() if k not in hidden}
                ranked = [c for c in ranked if c.chunk_id not in hidden]

        if use_reranker:
            if self._reranker is None:
                warnings.append("reranking was requested but no reranker is configured")
            else:
                ranked, score_kind = self._rerank(
                    query,
                    ranked,
                    chunks,
                    max(top_k, self._rerank_settings.depth),
                    stages,
                    stage_scores,
                    warnings,
                    score_kind,
                )

        adaptive = self._settings.adaptive_depth
        if adaptive.enabled:
            present = [c.chunk_id for c in ranked if c.chunk_id in chunks]
            signal = relevance_signal(present, stage_scores)
            if signal is not None:
                stage_name, values = signal
                keep = adaptive_cut(values, ratio=adaptive.ratio, min_k=adaptive.min_k, max_k=top_k)
                stages.append(
                    StageTrace(
                        name="adaptive_depth",
                        latency_ms=0.0,
                        detail={
                            "signal": stage_name,
                            "kept": keep,
                            "top_k": top_k,
                            "ratio": adaptive.ratio,
                            "min_k": adaptive.min_k,
                        },
                    )
                )
                top_k = keep

        hits: list[RetrievedChunk] = []
        for candidate in ranked:
            chunk = chunks.get(candidate.chunk_id)
            if chunk is None:
                continue
            hits.append(
                RetrievedChunk(
                    chunk=chunk,
                    rank=len(hits) + 1,
                    score=candidate.score,
                    score_kind=score_kind,
                    stage_scores={
                        stage: scores[candidate.chunk_id]
                        for stage, scores in stage_scores.items()
                        if candidate.chunk_id in scores
                    },
                )
            )
            if len(hits) >= top_k:
                break

        trace = RetrievalTrace(
            original_query=request.query,
            processed_query=query,
            mode=mode,
            stages=tuple(stages),
            total_latency_ms=_ms(started),
            warnings=tuple(warnings),
        )
        return RetrievalResult(
            query=request.query, collection=collection, hits=tuple(hits), trace=trace
        )

    # -- stages -------------------------------------------------------------

    @staticmethod
    def _stage(
        name: str, latency: float, score_kind: str, candidates: list[Candidate], **detail: object
    ) -> StageTrace:
        return StageTrace(
            name=name,
            latency_ms=latency,
            score_kind=score_kind,
            candidates=tuple(candidates),
            detail=dict(detail),
        )

    def _hybrid(
        self,
        query: str,
        collection: str,
        candidate_k: int,
        filters: MetadataFilter | None,
        access: frozenset[str] | None,
        stages: list[StageTrace],
        stage_scores: dict[str, dict[str, float]],
        warnings: list[str],
    ) -> tuple[list[Candidate], str]:
        dense = self._dense
        # The worker thread runs in a copy of this context, so its span nests under this request.
        dense_future: Future[tuple[list[Candidate], float]] = self._executor.submit(
            contextvars.copy_context().run,
            self._timed,
            "dense",
            lambda: dense.retrieve(query, collection, candidate_k, filters, access),
        )
        sparse_ranked, sparse_latency = self._timed(
            "sparse",
            lambda: self._sparse.retrieve(query, collection, candidate_k, filters, access),
        )
        stages.append(self._stage("sparse", sparse_latency, self._sparse.score_kind, sparse_ranked))
        stage_scores["sparse"] = {c.chunk_id: c.score for c in sparse_ranked}
        try:
            dense_ranked, dense_latency = dense_future.result()
        except ProviderError as exc:
            logger.warning("dense retrieval failed, continuing with sparse results: %s", exc)
            warnings.append(f"dense retrieval failed ({exc.code}); results are sparse-only")
            return sparse_ranked, self._sparse.score_kind
        stages.append(self._stage("dense", dense_latency, dense.score_kind, dense_ranked))
        stage_scores["dense"] = {c.chunk_id: c.score for c in dense_ranked}

        rankings = {"dense": dense_ranked, "sparse": sparse_ranked}
        weights = {"dense": self._settings.dense_weight, "sparse": self._settings.sparse_weight}
        if self._settings.fusion == "rrf":
            kind, detail = "rrf", {"k": self._settings.rrf_k, "weights": weights}
            fused, latency = self._timed(
                "fusion",
                lambda: reciprocal_rank_fusion(rankings, k=self._settings.rrf_k, weights=weights)[
                    :candidate_k
                ],
            )
        else:
            lower = (
                frozenset({"dense"}) if dense.score_kind == "euclidean_distance" else frozenset()
            )
            kind, detail = "convex", {"weights": weights}
            fused, latency = self._timed(
                "fusion",
                lambda: convex_combination(rankings, weights=weights, lower_is_better=lower)[
                    :candidate_k
                ],
            )
        stages.append(self._stage("fusion", latency, kind, fused, **detail))
        stage_scores["fusion"] = {c.chunk_id: c.score for c in fused}
        return fused, kind

    def _rerank(
        self,
        query: str,
        ranked: list[Candidate],
        chunks: dict[str, DocumentChunk],
        depth: int,
        stages: list[StageTrace],
        stage_scores: dict[str, dict[str, float]],
        warnings: list[str],
        score_kind: str,
    ) -> tuple[list[Candidate], str]:
        reranker = self._reranker
        if reranker is None:
            return ranked, score_kind
        # depth >= top_k, so every returned hit carries a reranker score of the same kind.
        head = [c for c in ranked[:depth] if c.chunk_id in chunks]
        tail = ranked[depth:]
        texts = [
            index_text(chunks[c.chunk_id], contextual_headers=self._contextual_headers)
            for c in head
        ]
        start = time.perf_counter()
        try:
            scores, _ = self._timed("rerank", lambda: reranker.score(query, texts))
        except ProviderError as exc:
            logger.warning("reranker failed, keeping first-stage order: %s", exc)
            warnings.append(f"reranker unavailable ({exc.code}); first-stage order kept")
            return ranked, score_kind
        order = sorted(range(len(head)), key=lambda i: (-scores[i], head[i].rank))
        reranked = [
            Candidate(chunk_id=head[i].chunk_id, score=scores[i], rank=pos)
            for pos, i in enumerate(order, 1)
        ]
        stages.append(
            self._stage(
                "rerank",
                _ms(start),
                reranker.score_kind,
                reranked,
                model=reranker.model,
                depth=depth,
            )
        )
        stage_scores["rerank"] = {c.chunk_id: c.score for c in reranked}
        # Candidates below the reranking depth keep their first-stage order after the reranked head.
        offset = len(reranked)
        tail_ranked = [
            Candidate(chunk_id=c.chunk_id, score=c.score, rank=offset + i)
            for i, c in enumerate(tail, 1)
        ]
        return reranked + tail_ranked, reranker.score_kind
