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
   score is below that fraction of the top hit's is dropped; with ``min_about_link`` one whose
   *about links* (those of weight 1: one side about the entity, the other mentioning it) score
   below it is dropped, so chunks linked only by co-mentions are not placed;
4. the top ``expand_k`` neighbours are placed from rank ``first_rank`` on, taking turns with the
   remaining hits (with ``first_rank`` 2: the first hit, the best neighbour, the second hit, ...);
   the hits above ``first_rank`` keep their ranks and the hits fill the rest up to ``top_k``.
   ``first_rank`` is lowered when needed so the placed chunks fit within ``top_k``. With
   ``protect_named`` a placed chunk never pushes a hit whose document title the question names
   (``named_by``) out of ``top_k``: the lowest unnamed hit from ``first_rank`` on gives way, or
   the chunk is not placed.

The graph is derived from the stored chunks and kept in memory per collection. The first query
builds it; the engine's own writes are applied to it as deltas, giving the graph a full rebuild
would give; a write by another process starts a rebuild in the background, and queries use the
previous graph (reported as stale) until it is done. Neighbours are limited to the chunks the
request's filters and access groups allow, read from the metadata store.
"""

from __future__ import annotations

import logging
import math
import sys
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

from rag_engine.config import GraphSettings
from rag_engine.core.models import (
    Candidate,
    RetrievalRequest,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
)
from rag_engine.retrieval.entities import about_keys, mention_candidates, named_by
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


@dataclass(frozen=True, slots=True)
class _Chunk:
    chunk_id: str
    #: Keys of what the chunk is about, sorted.
    about: tuple[str, ...]
    #: Keys of its name runs: always mentions (unless the chunk is about them).
    runs: tuple[str, ...]
    #: Keys of shorter spans that are not runs: mentions while some chunk is about them.
    spans: tuple[str, ...]


def _prepare(rows: Iterable[GraphRow]) -> dict[str, _Chunk]:
    """Entity keys of new chunks by chunk ID (a repeated ID keeps its last row); needs no graph."""
    chunks: dict[str, _Chunk] = {}
    for chunk_id, title, text in rows:
        runs, spans = mention_candidates(text)
        chunks[chunk_id] = _Chunk(
            chunk_id=chunk_id,
            about=tuple(sorted(sys.intern(key) for key in about_keys(title))),
            runs=tuple(sys.intern(key) for key in runs),
            spans=tuple(sys.intern(key) for key in spans - runs),
        )
    return chunks


#: Chunk IDs by entity key: one ID as a plain string (most keys have one chunk), else a set.
_Index = dict[str, str | set[str]]


def _index_add(index: _Index, key: str, chunk_id: str) -> bool:
    """Link ``chunk_id`` to ``key``; False if it already was."""
    linked = index.get(key)
    if linked is None:
        index[key] = chunk_id
    elif isinstance(linked, str):
        if linked == chunk_id:
            return False
        index[key] = {linked, chunk_id}
    elif chunk_id in linked:
        return False
    else:
        linked.add(chunk_id)
    return True


def _index_discard(index: _Index, key: str, chunk_id: str) -> bool:
    """Unlink ``chunk_id`` from ``key``; False if it was not linked."""
    linked = index.get(key)
    if linked is None:
        return False
    if isinstance(linked, str):
        if linked != chunk_id:
            return False
        del index[key]
        return True
    if chunk_id not in linked:
        return False
    linked.discard(chunk_id)
    if len(linked) == 1:
        index[key] = next(iter(linked))
    return True


def _members(index: _Index, key: str) -> Collection[str]:
    linked = index.get(key)
    if linked is None:
        return ()
    return (linked,) if isinstance(linked, str) else linked


class EntityGraph:
    """Chunks and the entities they are about or mention, as a bipartite graph.

    It is kept current with :meth:`add` and :meth:`remove`: after any sequence of them, its links
    and scores are exactly those of a graph built from the chunks left. That holds although a
    chunk's mentions depend on the other chunks (a span counts while a page is about it), since
    every chunk keeps its spans and adding or deleting the last page about a name updates the
    chunks with that span.
    """

    def __init__(self, rows: Iterable[GraphRow] = (), *, revision: int) -> None:
        self.revision = revision
        self._chunks: dict[str, _Chunk] = {}
        self._about: _Index = {}
        self._mentions: _Index = {}
        self._spans: _Index = {}
        #: Keys about or mentioned by some chunk, and links (about plus mention), kept counted.
        self._entities = 0
        self._links = 0
        self.add(rows)

    @property
    def size(self) -> int:
        return len(self._chunks)

    @property
    def entities(self) -> int:
        return self._entities

    @property
    def links(self) -> int:
        return self._links

    def __contains__(self, chunk_id: object) -> bool:
        return chunk_id in self._chunks

    def _link(self, index: _Index, key: str, chunk_id: str) -> None:
        """Add an about (``index`` is ``_about``) or mention link, keeping the counts."""
        new_key = key not in self._about and key not in self._mentions
        if _index_add(index, key, chunk_id):
            self._links += 1
            self._entities += new_key

    def _unlink(self, index: _Index, key: str, chunk_id: str) -> None:
        if _index_discard(index, key, chunk_id):
            self._links -= 1
            self._entities -= key not in self._about and key not in self._mentions

    def _mentions_of(self, chunk: _Chunk) -> list[str]:
        """The chunk's mentions now, sorted: ``runs | (spans & known) - about``."""
        about = chunk.about
        mentions = [key for key in chunk.runs if key not in about]
        mentions += [key for key in chunk.spans if key in self._about and key not in about]
        mentions.sort()
        return mentions

    def add(self, rows: Iterable[GraphRow]) -> None:
        """Add chunks (chunk ID, document title, text); a chunk already here is replaced."""
        self.add_prepared(_prepare(rows))

    def add_prepared(self, chunks: dict[str, _Chunk]) -> None:
        """Add chunks from :func:`_prepare`, which can run outside any lock."""
        self.remove([chunk_id for chunk_id in chunks if chunk_id in self._chunks])
        if not chunks:
            return
        newly_known: list[str] = []
        for chunk_id, chunk in chunks.items():
            self._chunks[chunk_id] = chunk
            for key in chunk.about:
                if key not in self._about:
                    newly_known.append(key)
                self._link(self._about, key, chunk_id)
            for key in chunk.spans:
                _index_add(self._spans, key, chunk_id)
        # A name that now has a page becomes a mention of the older chunks with that span. None of
        # them is about it (it had no page) and none has it as a run (spans exclude runs).
        for key in newly_known:
            for other in _members(self._spans, key):
                if other not in chunks:
                    self._link(self._mentions, key, other)
        for chunk_id, chunk in chunks.items():
            for key in self._mentions_of(chunk):
                self._link(self._mentions, key, chunk_id)

    def remove(self, chunk_ids: Iterable[str]) -> None:
        """Remove chunks; IDs not in the graph are ignored."""
        # Read every removed chunk's mentions before the index changes (known keys among them).
        removed = [
            (chunk, self._mentions_of(chunk))
            for chunk_id in dict.fromkeys(chunk_ids)
            if (chunk := self._chunks.get(chunk_id)) is not None
        ]
        if not removed:
            return
        unknown: list[str] = []
        for chunk, mentions in removed:
            chunk_id = chunk.chunk_id
            del self._chunks[chunk_id]
            for key in chunk.about:
                self._unlink(self._about, key, chunk_id)
                if key not in self._about:
                    unknown.append(key)
            for key in mentions:
                self._unlink(self._mentions, key, chunk_id)
            for key in chunk.spans:
                _index_discard(self._spans, key, chunk_id)
        # A name whose last page is gone is no longer a mention of the chunks with that span.
        for key in unknown:
            if key not in self._about:
                for other in list(_members(self._spans, key)):
                    self._unlink(self._mentions, key, other)

    def neighbours(
        self,
        seeds: Sequence[tuple[str, float]],
        *,
        max_entity_chunks: int,
        co_mention_weight: float,
    ) -> tuple[dict[str, float], int]:
        """Link scores of the chunks linked to ``seeds`` (chunk ID, weight); and entities used."""
        size = len(self._chunks)
        scores: dict[str, float] = {}
        seed_ids: set[str] = set()
        used: set[str] = set()
        for chunk_id, weight in seeds:
            chunk = self._chunks.get(chunk_id)
            if chunk is None:
                continue
            seed_ids.add(chunk_id)
            # Sum link weights in key order so hash randomization cannot break score ties.
            for key, seed_is_about in [(k, True) for k in chunk.about] + [
                (k, False) for k in self._mentions_of(chunk)
            ]:
                about = _members(self._about, key)
                mentions = _members(self._mentions, key)
                # A chunk is about an entity or mentions it, never both.
                df = len(about) + len(mentions)
                if df < 2 or df > max_entity_chunks:
                    continue
                used.add(key)
                base = weight * math.log1p(size / df)
                # A seed about the entity links fully to chunks that mention it, and the other
                # way round; same-side links (both about, both mention) weigh co_mention_weight.
                about_link = co_mention_weight if seed_is_about else 1.0
                mention_link = 1.0 if seed_is_about else co_mention_weight
                for linked, link in ((about, about_link), (mentions, mention_link)):
                    if link <= 0.0:
                        continue
                    for other in linked:
                        scores[other] = scores.get(other, 0.0) + base * link
        return {c: s for c, s in scores.items() if c not in seed_ids}, len(used)


#: The revision of a graph known to miss some write (another process wrote to the collection).
STALE = -1


@dataclass
class _Build:
    """A graph being built in a background thread from the collection at ``revision``."""

    revision: int
    #: Engine writes made during the build, replayed on the new graph: (added, removed).
    pending: list[tuple[dict[str, _Chunk], list[str]]] = field(default_factory=list)
    #: Revision bumps of those writes, and whether each bumped it by exactly one.
    bumps: int = 0
    contiguous: bool = True
    done: threading.Event = field(default_factory=threading.Event)
    error: BaseException | None = None
    built_ms: float | None = None


@dataclass(frozen=True)
class GraphLookup:
    """What :meth:`GraphIndexCache.lookup` found."""

    links: dict[str, float]
    entities_used: int
    #: With ``about=True``: the about-link part of each neighbour's score (the scores
    #: ``co_mention_weight`` 0 gives); otherwise empty.
    about_links: dict[str, float]
    graph_chunks: int
    graph_entities: int
    #: Build time (ms) of the graph this lookup waited for; None if it was ready.
    build_ms: float | None
    #: True if the graph misses a write by another process (a rebuild is running).
    stale: bool


class GraphIndexCache:
    """One :class:`EntityGraph` per collection, kept current without blocking queries.

    - The first query on a collection builds its graph and waits for it (:meth:`warm` builds
      ahead of queries).
    - Writes the engine makes inside :meth:`writing` are applied to the graph as deltas.
    - Any other change of the collection's revision (another process wrote) starts a rebuild in a
      background thread; queries keep using the current graph, reported as stale, until the new
      one replaces it. Engine writes made during a build are replayed on the new graph.

    Lock order: ``_write_lock`` before ``_lock``. ``_lock`` guards the graphs and their contents
    and is held only for in-memory work.
    """

    def __init__(self, store: MetadataStore) -> None:
        self._store = store
        self._graphs: dict[str, EntityGraph] = {}
        self._builds: dict[str, _Build] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()

    def lookup(
        self,
        collection: str,
        seeds: Sequence[tuple[str, float]],
        *,
        max_entity_chunks: int,
        co_mention_weight: float,
        about: bool = False,
    ) -> GraphLookup:
        """Neighbours of ``seeds`` in the graph of ``collection`` (``EntityGraph.neighbours``);
        with ``about``, also their about-link scores, from the same graph."""
        build_ms: float | None = None
        while True:
            revision = self._store.collection_revision(collection)
            with self._lock:
                graph = self._graphs.get(collection)
                build = self._builds.get(collection)
                if graph is not None and (graph.revision == revision or build is not None):
                    links, used = graph.neighbours(
                        seeds,
                        max_entity_chunks=max_entity_chunks,
                        co_mention_weight=co_mention_weight,
                    )
                    about_links = (
                        graph.neighbours(
                            seeds, max_entity_chunks=max_entity_chunks, co_mention_weight=0.0
                        )[0]
                        if about
                        else {}
                    )
                    return GraphLookup(
                        links=links,
                        entities_used=used,
                        about_links=about_links,
                        graph_chunks=graph.size,
                        graph_entities=graph.entities,
                        build_ms=build_ms,
                        stale=graph.revision != revision,
                    )
            if build is None:
                build = self._start(collection)
                if build is None or graph is not None:
                    continue  # current after all, or serve the old graph while this one builds
            build.done.wait()
            if build.error is not None:
                raise build.error
            build_ms = build.built_ms

    def _start(self, collection: str) -> _Build | None:
        """Start building the graph of ``collection`` unless it is current or being built."""
        with self._write_lock, self._lock:
            build = self._builds.get(collection)
            if build is not None:
                return build
            # No engine write is in flight: every later one is recorded in ``pending``.
            revision = self._store.collection_revision(collection)
            graph = self._graphs.get(collection)
            if graph is not None and graph.revision == revision:
                return None
            build = self._builds[collection] = _Build(revision=revision)
        threading.Thread(
            target=self._run, args=(collection, build), name="graph-build", daemon=True
        ).start()
        return build

    def _run(self, collection: str, build: _Build) -> None:
        started = time.perf_counter()
        try:
            graph = EntityGraph(self._rows(collection), revision=build.revision)
        except BaseException as exc:  # reported to the queries waiting for it
            logger.exception("could not build the entity graph of %r", collection)
            with self._lock:
                if self._builds.get(collection) is build:
                    del self._builds[collection]
            build.error = exc
            build.done.set()
            return
        with self._write_lock, self._lock:
            if self._builds.get(collection) is build:  # not evicted meanwhile
                for added, removed in build.pending:
                    graph.remove(removed)
                    graph.add_prepared(added)
                now = self._store.collection_revision(collection)
                current = build.contiguous and now == build.revision + build.bumps
                graph.revision = now if current else STALE
                self._graphs[collection] = graph
                del self._builds[collection]
            build.built_ms = _ms(started)
        # Before waking the waiting queries: once they return, the process may close its streams.
        logger.debug(
            "built the entity graph of %r: %d chunks, %d entities, %d links in %.0f ms",
            collection,
            graph.size,
            graph.entities,
            graph.links,
            build.built_ms,
        )
        build.done.set()

    def _rows(self, collection: str) -> Iterable[GraphRow]:
        ids = self._store.chunk_ids(collection)
        for start in range(0, len(ids), _READ_BATCH):
            batch = ids[start : start + _READ_BATCH]
            chunks = self._store.get_chunks(collection, batch)
            for chunk_id in batch:
                chunk = chunks.get(chunk_id)
                if chunk is not None:
                    yield chunk_id, chunk.metadata.document_title, chunk.text

    @contextmanager
    def writing(self, collection: str) -> Iterator[Callable[..., None]]:
        """Wrap one write to the metadata store so the graph can apply it as a delta.

        The body performs one write and then calls the yielded function with the chunks it added
        (chunk ID, document title, text) and the chunk IDs it removed. If the revision moved by
        more than one (another process wrote too), the delta is still applied but the graph is
        stale and the next query starts a rebuild.
        """
        with self._write_lock:
            before = self._store.collection_revision(collection)

            def record(*, added: Sequence[GraphRow] = (), removed: Sequence[str] = ()) -> None:
                after = self._store.collection_revision(collection)
                if after == before:
                    return  # nothing was written
                with self._lock:
                    wanted = collection in self._graphs or collection in self._builds
                if not wanted:
                    return
                try:
                    chunks = _prepare(added)
                except Exception:  # the write is committed; the graph must not serve it stale
                    logger.exception("could not update the entity graph of %r", collection)
                    self.evict(collection)
                    return
                contiguous = after == before + 1
                with self._lock:
                    build = self._builds.get(collection)
                    if build is not None:
                        build.pending.append((chunks, list(removed)))
                        build.bumps += after - before
                        build.contiguous = build.contiguous and contiguous
                    graph = self._graphs.get(collection)
                    if graph is None:
                        return
                    try:
                        graph.remove(removed)
                        graph.add_prepared(chunks)
                    except Exception:
                        logger.exception("could not update the entity graph of %r", collection)
                        del self._graphs[collection]
                        return
                    if contiguous and graph.revision == before:
                        graph.revision = after
                    else:
                        graph.revision = STALE

            yield record

    def warm(self, collections: Iterable[str]) -> threading.Thread:
        """Build the graphs of ``collections`` one after another in a background thread."""

        def run() -> None:
            for collection in collections:
                try:
                    build = self._start(collection)
                except Exception:
                    logger.exception("could not start the entity graph of %r", collection)
                    continue
                if build is not None:
                    build.done.wait()

        thread = threading.Thread(target=run, name="graph-warm", daemon=True)
        thread.start()
        return thread

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the builds running now; False if one is still running after ``timeout``."""
        with self._lock:
            builds = list(self._builds.values())
        deadline = None if timeout is None else time.monotonic() + timeout
        for build in builds:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not build.done.wait(remaining):
                return False
        return True

    def evict(self, collection: str) -> None:
        """Drop the graph of ``collection`` and forget a build of it that is running."""
        with self._lock:
            self._graphs.pop(collection, None)
            self._builds.pop(collection, None)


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
        seeds = [
            (hit.chunk.id, 1.0 / rank)
            for rank, hit in enumerate(result.hits[: settings.seed_k], start=1)
        ]
        found = self._cache.lookup(
            collection,
            seeds,
            max_entity_chunks=settings.max_entity_chunks,
            co_mention_weight=settings.co_mention_weight,
            about=settings.min_about_link > 0,
        )
        links, entities, about = found.links, found.entities_used, found.about_links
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
        below_about = 0
        if settings.min_about_link > 0:
            kept = [n for n in ranked if about.get(n.chunk_id, 0.0) >= settings.min_about_link]
            below_about = len(ranked) - len(kept)
            ranked = kept
        placed = self._hydrate(ranked, collection)

        question = result.trace.original_query
        named: Callable[[RetrievedChunk], bool] | None = (
            (lambda hit: named_by(question, hit.chunk.metadata.document_title or ""))
            if settings.protect_named
            else None
        )
        hits = list(result.hits)
        candidates: list[Candidate] = []
        landed: list[tuple[_Neighbour, RetrievedChunk]] = []
        if placed:
            expanded = self._place(
                result.hits, placed, top_k, first_rank=settings.first_rank, named=named
            )
            ids = {hit.chunk.id for hit in expanded}
            landed = [(n, chunk) for n, chunk in placed if n.chunk_id in ids]
            if landed:
                hits = expanded
                candidates = [
                    Candidate(chunk_id=hit.chunk.id, score=hit.score, rank=hit.rank) for hit in hits
                ]
        stage = StageTrace(
            name="graph",
            latency_ms=_ms(started),
            score_kind=SCORE_KIND if landed else None,
            candidates=tuple(candidates),
            detail={
                "seeds": len(seeds),
                "entities": entities,
                "neighbours": len(links),
                "placed": [
                    {
                        "chunk_id": n.chunk_id,
                        "link": round(n.link, 6),
                        "query": round(n.query, 6),
                        **(
                            {"about": round(about.get(n.chunk_id, 0.0), 6)}
                            if settings.min_about_link > 0
                            else {}
                        ),
                    }
                    for n, _ in landed
                ],
                "built": found.build_ms is not None,
                "build_ms": found.build_ms,
                "stale": found.stale,
                "graph_chunks": found.graph_chunks,
                "graph_entities": found.graph_entities,
                "seed_k": settings.seed_k,
                "expand_k": settings.expand_k,
                "first_rank": settings.first_rank,
                "min_query_ratio": settings.min_query_ratio,
                "below_ratio": below_ratio,
                "min_about_link": settings.min_about_link,
                "below_about": below_about,
                "protect_named": settings.protect_named,
                "named": sum(named(hit) for hit in hits[:top_k]) if named is not None else 0,
                "unplaced": len(placed) - len(landed),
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
        named: Callable[[RetrievedChunk], bool] | None = None,
    ) -> list[RetrievedChunk]:
        """Hits above ``first_rank`` stay; from there placed chunks and hits take turns.

        ``first_rank`` is lowered when needed so every placed chunk lands within ``top_k`` (with
        ``top_k`` 5 and one placed chunk: rank 5). With ``named``, only the hits within ``top_k``
        and the placed chunks are candidates, and filling ``top_k`` in that order keeps every
        named candidate: an unnamed one is skipped when the places left are needed for the named
        candidates after it.
        """
        graph_hits = [hit for _, hit in placed]
        first_rank = max(2, min(first_rank, top_k - 2 * (len(graph_hits) - 1)))
        head = list(hits[: first_rank - 1])
        kept = {hit.chunk.id for hit in head}
        tail = [hit for hit in graph_hits if hit.chunk.id not in kept]
        # With ``named`` a candidate past ``top_k`` may still be kept, so nothing is cut here.
        limit = max(top_k, len(hits)) + (len(tail) if named is not None else 0)
        merged = head + interleave([tail, list(hits[first_rank - 1 :])], limit - len(head))
        if named is not None:
            allowed = {hit.chunk.id for hit in hits[:top_k]} | {hit.chunk.id for hit in graph_hits}
            candidates = [hit for hit in merged if hit.chunk.id in allowed]
            flags = [named(hit) for hit in candidates]
            ahead = sum(flags)
            chosen: list[RetrievedChunk] = []
            for hit, flag in zip(candidates, flags, strict=True):
                ahead -= flag
                left = top_k - len(chosen)
                if left > 0 and (flag or left > ahead):
                    chosen.append(hit)
            merged = chosen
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
