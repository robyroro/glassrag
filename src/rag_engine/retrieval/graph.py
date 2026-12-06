"""Graph expansion: add chunks that share entities with the top hits.

A multi-hop question ("Who is the spouse of the Green performer?") needs a passage that shares
few words with it (the Steve Hillage page) but is named by a passage retrieval already finds (the
album page mentions Steve Hillage). This module links chunks through the entities they are about
(their document title) and mention (proper-noun phrases, see ``rag_engine.retrieval.entities``),
without any model, and places the best-linked chunks among the hits:

1. the top ``seed_k`` hits are the seeds, weighted ``1 / rank``;
2. every chunk that shares an entity with a seed is a neighbour. A link weighs 1 when one side is
   about the entity and the other mentions it, and ``co_mention_weight`` when both mention it or
   both are about it; each entity weighs ``log(1 + N / df)``, and entities linked to more than
   ``max_entity_chunks`` chunks are ignored;
3. a neighbour's score is its link score (scaled to the best neighbour's) plus ``query_weight``
   times its BM25 score for the query (scaled the same way), since the question says which of an
   album's producer, label and studio is wanted. With ``min_query_ratio`` a neighbour whose BM25
   score is below that fraction of the top hit's is dropped;
4. the top ``expand_k`` neighbours are placed from rank ``first_rank`` on, taking turns with the
   remaining hits (with ``first_rank`` 2: the first hit, the best neighbour, the second hit, ...);
   the hits above ``first_rank`` keep their ranks and the hits fill the rest up to ``top_k``.
   ``first_rank`` is lowered when needed so the placed chunks fit within ``top_k``.

The graph is derived from the stored chunks and kept in memory per collection, keyed by the
collection's revision: the first graph query after any write rebuilds it. Neighbours are limited
to the chunks the request's filters and access groups allow, read from the metadata store.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rag_engine.config import GraphSettings
from rag_engine.core.models import (
    Candidate,
    RetrievalRequest,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
)
from rag_engine.retrieval.entities import about_keys, mention_keys
from rag_engine.retrieval.multistep import interleave
from rag_engine.retrieval.retrievers import BM25Retriever
from rag_engine.storage.metadata import MetadataStore

logger = logging.getLogger(__name__)

SCORE_KIND = "merged_graph"
_READ_BATCH = 2000

#: A chunk for the graph: its ID, its document title and its text.
GraphRow = tuple[str, str, str]


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 3)


class EntityGraph:
    """Chunks and the entities they are about or mention, as a bipartite graph."""

    def __init__(self, rows: Iterable[GraphRow], *, revision: int) -> None:
        self.revision = revision
        rows = list(rows)
        abouts = [about_keys(title) for _, title, _ in rows]
        known = frozenset().union(*abouts)
        entity_ids: dict[str, int] = {}

        def ids(keys: Iterable[str]) -> tuple[int, ...]:
            # Sum link weights in key order so hash randomization cannot break score ties.
            return tuple(entity_ids.setdefault(key, len(entity_ids)) for key in sorted(keys))

        self.chunk_ids: list[str] = []
        self._position: dict[str, int] = {}
        self._chunk_about: list[tuple[int, ...]] = []
        self._chunk_mentions: list[tuple[int, ...]] = []
        for (chunk_id, _, text), about in zip(rows, abouts, strict=True):
            self._position[chunk_id] = len(self.chunk_ids)
            self.chunk_ids.append(chunk_id)
            self._chunk_about.append(ids(about))
            # A page's own subject is what it is about, not one of its mentions.
            self._chunk_mentions.append(ids(mention_keys(text, known) - about))
        self.entities = len(entity_ids)
        self._about: list[list[int]] = [[] for _ in range(self.entities)]
        self._mentions: list[list[int]] = [[] for _ in range(self.entities)]
        for position in range(len(self.chunk_ids)):
            for entity in self._chunk_about[position]:
                self._about[entity].append(position)
            for entity in self._chunk_mentions[position]:
                self._mentions[entity].append(position)
        size = len(self.chunk_ids)
        # Chunks linked to an entity; a chunk is about or mentions it, never both.
        self._df = [len(a) + len(m) for a, m in zip(self._about, self._mentions, strict=True)]
        self._idf = [math.log1p(size / df) if df else 0.0 for df in self._df]
        self.links = sum(self._df)

    @property
    def size(self) -> int:
        return len(self.chunk_ids)

    def neighbours(
        self,
        seeds: Sequence[tuple[str, float]],
        *,
        max_entity_chunks: int,
        co_mention_weight: float,
    ) -> tuple[dict[str, float], int]:
        """Link scores of the chunks linked to ``seeds`` (chunk ID, weight); and entities used."""
        scores: dict[int, float] = {}
        seed_positions: set[int] = set()
        used: set[int] = set()
        for chunk_id, weight in seeds:
            position = self._position.get(chunk_id)
            if position is None:
                continue
            seed_positions.add(position)
            about = self._chunk_about[position]
            mentions = self._chunk_mentions[position]
            for entity, seed_is_about in [(e, True) for e in about] + [
                (e, False) for e in mentions
            ]:
                df = self._df[entity]
                if df < 2 or df > max_entity_chunks:
                    continue
                used.add(entity)
                base = weight * self._idf[entity]
                # A seed about the entity links fully to chunks that mention it, and the other
                # way round; same-side links (both about, both mention) weigh co_mention_weight.
                about_link = co_mention_weight if seed_is_about else 1.0
                mention_link = 1.0 if seed_is_about else co_mention_weight
                for linked, link in (
                    (self._about[entity], about_link),
                    (self._mentions[entity], mention_link),
                ):
                    if link <= 0.0:
                        continue
                    for other in linked:
                        scores[other] = scores.get(other, 0.0) + base * link
        return (
            {self.chunk_ids[p]: s for p, s in scores.items() if p not in seed_positions},
            len(used),
        )


class GraphIndexCache:
    """One :class:`EntityGraph` per collection, rebuilt when the collection's revision changes."""

    def __init__(self, store: MetadataStore) -> None:
        self._store = store
        self._graphs: dict[str, EntityGraph] = {}
        self._lock = threading.Lock()

    def get(self, collection: str) -> tuple[EntityGraph, float | None]:
        """A current graph of ``collection``, and its build time in ms if it was (re)built now."""
        cached = self._graphs.get(collection)
        if cached is not None and cached.revision == self._store.collection_revision(collection):
            return cached, None
        with self._lock:
            # Read the revision first: a write during the build makes the next query rebuild.
            revision = self._store.collection_revision(collection)
            cached = self._graphs.get(collection)
            if cached is not None and cached.revision == revision:
                return cached, None
            start = time.perf_counter()
            graph = EntityGraph(self._rows(collection), revision=revision)
            self._graphs[collection] = graph
            built_ms = _ms(start)
            logger.info(
                "built the entity graph of %r: %d chunks, %d entities, %d links in %.0f ms",
                collection,
                graph.size,
                graph.entities,
                graph.links,
                built_ms,
            )
            return graph, built_ms

    def _rows(self, collection: str) -> Iterable[GraphRow]:
        ids = self._store.chunk_ids(collection)
        for start in range(0, len(ids), _READ_BATCH):
            batch = ids[start : start + _READ_BATCH]
            chunks = self._store.get_chunks(collection, batch)
            for chunk_id in batch:
                chunk = chunks.get(chunk_id)
                if chunk is not None:
                    yield chunk_id, chunk.metadata.document_title, chunk.text

    def evict(self, collection: str) -> None:
        self._graphs.pop(collection, None)


@dataclass(frozen=True)
class _Neighbour:
    chunk_id: str
    link: float
    query: float
    score: float


class GraphExpander:
    """Places chunks linked to a result's top hits among its hits (see the module docstring)."""

    def __init__(
        self,
        *,
        cache: GraphIndexCache,
        store: MetadataStore,
        sparse: BM25Retriever,
        settings: GraphSettings,
    ) -> None:
        self._cache = cache
        self._store = store
        self._sparse = sparse
        self._settings = settings

    def expand(
        self, request: RetrievalRequest, result: RetrievalResult, *, top_k: int
    ) -> RetrievalResult:
        started = time.perf_counter()
        settings = self._settings
        collection = request.collection
        graph, built_ms = self._cache.get(collection)
        seeds = [
            (hit.chunk.id, 1.0 / rank)
            for rank, hit in enumerate(result.hits[: settings.seed_k], start=1)
        ]
        links, entities = graph.neighbours(
            seeds,
            max_entity_chunks=settings.max_entity_chunks,
            co_mention_weight=settings.co_mention_weight,
        )
        if links and (request.filters or request.access_groups is not None):
            allowed = set(
                self._store.filtered_chunk_ids(collection, request.filters, request.access_groups)
            )
            links = {chunk_id: s for chunk_id, s in links.items() if chunk_id in allowed}
        top_hit = result.hits[0].chunk.id if result.hits else None
        ranked, top_match = self._rank(links, result.trace.processed_query, collection, top_hit)
        below_ratio = 0
        if settings.min_query_ratio > 0 and top_match > 0:
            threshold = settings.min_query_ratio * top_match
            kept = [n for n in ranked if n.query >= threshold]
            below_ratio = len(ranked) - len(kept)
            ranked = kept
        placed = self._hydrate(ranked, collection)

        hits = list(result.hits)
        candidates: list[Candidate] = []
        if placed:
            hits = self._place(result.hits, placed, top_k, first_rank=settings.first_rank)
            candidates = [
                Candidate(chunk_id=hit.chunk.id, score=hit.score, rank=hit.rank) for hit in hits
            ]
        stage = StageTrace(
            name="graph",
            latency_ms=_ms(started),
            score_kind=SCORE_KIND if placed else None,
            candidates=tuple(candidates),
            detail={
                "seeds": len(seeds),
                "entities": entities,
                "neighbours": len(links),
                "placed": [
                    {"chunk_id": n.chunk_id, "link": round(n.link, 6), "query": round(n.query, 6)}
                    for n, _ in placed
                ],
                "built": built_ms is not None,
                "build_ms": built_ms,
                "graph_chunks": graph.size,
                "graph_entities": graph.entities,
                "seed_k": settings.seed_k,
                "expand_k": settings.expand_k,
                "first_rank": settings.first_rank,
                "min_query_ratio": settings.min_query_ratio,
                "below_ratio": below_ratio,
            },
        )
        trace = result.trace
        return RetrievalResult(
            query=result.query,
            collection=result.collection,
            hits=tuple(hits),
            trace=RetrievalTrace(
                original_query=trace.original_query,
                processed_query=trace.processed_query,
                mode=trace.mode,
                stages=(*trace.stages, stage),
                total_latency_ms=round(trace.total_latency_ms + stage.latency_ms, 3),
                warnings=trace.warnings,
            ),
        )

    def _rank(
        self, links: dict[str, float], query: str, collection: str, top_hit: str | None
    ) -> tuple[list[_Neighbour], float]:
        """Neighbours by score, and the top hit's BM25 score (0 without the ratio threshold)."""
        if not links:
            return [], 0.0
        settings = self._settings
        ratio = settings.min_query_ratio > 0 and top_hit is not None
        scored = [*links, top_hit] if ratio and top_hit is not None else list(links)
        matches = (
            self._sparse.score_ids(query, collection, scored)
            if settings.query_weight > 0 or ratio
            else {}
        )
        top_hit_match = matches.get(top_hit, 0.0) if ratio and top_hit is not None else 0.0
        if top_hit is not None and top_hit not in links:
            matches.pop(top_hit, None)
        top_link = max(links.values())
        top_match = max(matches.values(), default=0.0)
        neighbours = [
            _Neighbour(
                chunk_id=chunk_id,
                link=link,
                query=matches.get(chunk_id, 0.0),
                score=link / top_link
                + (
                    settings.query_weight * matches.get(chunk_id, 0.0) / top_match
                    if top_match > 0
                    else 0.0
                ),
            )
            for chunk_id, link in links.items()
        ]
        neighbours.sort(key=lambda n: (-n.score, -n.link, n.chunk_id))
        return neighbours, top_hit_match

    def _hydrate(
        self, ranked: Sequence[_Neighbour], collection: str
    ) -> list[tuple[_Neighbour, RetrievedChunk]]:
        wanted = ranked[: self._settings.expand_k]
        chunks = self._store.get_chunks(collection, [n.chunk_id for n in wanted])
        placed: list[tuple[_Neighbour, RetrievedChunk]] = []
        for neighbour in wanted:
            chunk = chunks.get(neighbour.chunk_id)
            if chunk is None:
                continue  # deleted since the graph was built
            placed.append(
                (
                    neighbour,
                    RetrievedChunk(
                        chunk=chunk,
                        rank=len(placed) + 1,
                        score=neighbour.score,
                        score_kind="graph",
                        stage_scores={"graph": neighbour.link, "graph_query": neighbour.query},
                    ),
                )
            )
        return placed

    @staticmethod
    def _place(
        hits: Sequence[RetrievedChunk],
        placed: Sequence[tuple[_Neighbour, RetrievedChunk]],
        top_k: int,
        *,
        first_rank: int = 2,
    ) -> list[RetrievedChunk]:
        """Hits above ``first_rank`` stay; from there placed chunks and hits take turns.

        ``first_rank`` is lowered when needed so every placed chunk lands within ``top_k`` (with
        ``top_k`` 5 and one placed chunk: rank 5).
        """
        graph_hits = [hit for _, hit in placed]
        first_rank = max(2, min(first_rank, top_k - 2 * (len(graph_hits) - 1)))
        head = list(hits[: first_rank - 1])
        kept = {hit.chunk.id for hit in head}
        tail = [hit for hit in graph_hits if hit.chunk.id not in kept]
        limit = max(top_k, len(hits))
        merged = head + interleave([tail, list(hits[first_rank - 1 :])], limit - len(head))
        original = {hit.chunk.id: hit for hit in hits}
        linked = {hit.chunk.id: hit for hit in graph_hits}
        result: list[RetrievedChunk] = []
        for rank, hit in enumerate(merged[:top_k], start=1):
            chunk_id = hit.chunk.id
            stage_scores = dict(original[chunk_id].stage_scores) if chunk_id in original else {}
            if chunk_id in linked:
                stage_scores.update(linked[chunk_id].stage_scores)
            result.append(
                RetrievedChunk(
                    chunk=hit.chunk,
                    rank=rank,
                    score=1.0 / rank,  # the placement orders by turns, not by a model score
                    score_kind=SCORE_KIND,
                    stage_scores=stage_scores,
                )
            )
        return result
