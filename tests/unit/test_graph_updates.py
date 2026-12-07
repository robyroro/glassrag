"""Incremental entity graph updates and the background-building graph cache."""

from __future__ import annotations

import math
import random
import threading
from collections.abc import Iterable, Sequence
from types import SimpleNamespace

import pytest

from rag_engine.retrieval.entities import about_keys, mention_candidates, mention_keys
from rag_engine.retrieval.graph import STALE, EntityGraph, GraphIndexCache, GraphRow


class ReferenceGraph:
    """The graph as built before incremental updates (v0.7.0), kept as the oracle."""

    def __init__(self, rows: Iterable[GraphRow]) -> None:
        rows = list(rows)
        abouts = [about_keys(title) for _, title, _ in rows]
        known = frozenset().union(*abouts)
        entity_ids: dict[str, int] = {}

        def ids(keys: Iterable[str]) -> tuple[int, ...]:
            return tuple(entity_ids.setdefault(key, len(entity_ids)) for key in sorted(keys))

        self.chunk_ids: list[str] = []
        self._position: dict[str, int] = {}
        self._chunk_about: list[tuple[int, ...]] = []
        self._chunk_mentions: list[tuple[int, ...]] = []
        for (chunk_id, _, text), about in zip(rows, abouts, strict=True):
            self._position[chunk_id] = len(self.chunk_ids)
            self.chunk_ids.append(chunk_id)
            self._chunk_about.append(ids(about))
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
        self._df = [len(a) + len(m) for a, m in zip(self._about, self._mentions, strict=True)]
        self._idf = [math.log1p(size / df) if df else 0.0 for df in self._df]
        self.links = sum(self._df)

    def neighbours(
        self,
        seeds: Sequence[tuple[str, float]],
        *,
        max_entity_chunks: int,
        co_mention_weight: float,
    ) -> tuple[dict[str, float], int]:
        scores: dict[int, float] = {}
        seed_positions: set[int] = set()
        used: set[int] = set()
        for chunk_id, weight in seeds:
            position = self._position.get(chunk_id)
            if position is None:
                continue
            seed_positions.add(position)
            pairs = [(e, True) for e in self._chunk_about[position]]
            pairs += [(e, False) for e in self._chunk_mentions[position]]
            for entity, seed_is_about in pairs:
                df = self._df[entity]
                if df < 2 or df > max_entity_chunks:
                    continue
                used.add(entity)
                base = weight * self._idf[entity]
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


def assert_same(graph: EntityGraph, rows: dict[str, tuple[str, str]]) -> None:
    """The graph scores every seed exactly like a graph built from ``rows``."""
    reference = ReferenceGraph((cid, title, text) for cid, (title, text) in rows.items())
    assert graph.size == len(rows)
    assert (graph.entities, graph.links) == (reference.entities, reference.links)
    ids = sorted(rows)
    seed_sets = [[(cid, 1.0)] for cid in ids]
    triples = zip(ids, ids[1:], ids[2:], strict=False)
    seed_sets += [[(a, 1.0), (b, 0.5), (c, 1 / 3)] for a, b, c in triples]
    for seeds in seed_sets:
        for max_entity_chunks, co in ((50, 0.25), (3, 0.0), (8, 1.0)):
            got = graph.neighbours(seeds, max_entity_chunks=max_entity_chunks, co_mention_weight=co)
            want = reference.neighbours(
                seeds, max_entity_chunks=max_entity_chunks, co_mention_weight=co
            )
            assert got == want, seeds  # exact: same floats, summed in the same order


def test_mention_keys_are_runs_plus_known_spans() -> None:
    text = "Oscar Winner Tom Hanks met the Bank of the West board in New York City."
    runs, spans = mention_candidates(text)
    assert "tom hanks" in spans and "tom hanks" not in runs
    known = {"tom hanks", "west", "york"}
    assert mention_keys(text, known) == runs | (spans & known)


def test_a_new_page_turns_spans_into_mentions_and_deleting_it_undoes_that() -> None:
    rows = {
        "award": ("Oscars", "Oscar Winner Tom Hanks spoke."),
        "film": ("Big (film)", "Big stars Tom Hanks."),
    }
    graph = EntityGraph(((c, t, x) for c, (t, x) in rows.items()), revision=1)
    assert_same(graph, rows)
    # "tom hanks" is a run in the film page but only a span of the award page's run.
    links, _ = graph.neighbours([("film", 1.0)], max_entity_chunks=50, co_mention_weight=1.0)
    assert "award" not in links
    rows["hanks"] = ("Tom Hanks", "Tom Hanks is an actor.")
    graph.add([("hanks", *rows["hanks"])])
    assert_same(graph, rows)
    links, _ = graph.neighbours([("hanks", 1.0)], max_entity_chunks=50, co_mention_weight=1.0)
    assert set(links) == {"award", "film"}
    del rows["hanks"]
    graph.remove(["hanks"])
    assert_same(graph, rows)
    links, _ = graph.neighbours([("film", 1.0)], max_entity_chunks=50, co_mention_weight=1.0)
    assert "award" not in links


NAMES = [
    "Steve Hillage", "Hillage", "Virgin Records", "Virgin", "Tom Hanks", "Hanks", "Bank of the West",
    "West", "New York", "York", "Green", "Miquette Giraudy", "Tubular Bells", "Ludwig van Beethoven",
    "Beethoven", "Academy Award",
]  # fmt: skip
WORDS = "the album was released by a label in and played with married toured".split()


def _row(rng: random.Random) -> tuple[str, str]:
    title = rng.choice(NAMES) + rng.choice(["", "", " (album)", ", Inc"])
    sentences = []
    for _ in range(rng.randint(1, 4)):
        names = " ".join(rng.sample(NAMES, rng.randint(1, 3)))  # runs with spans inside
        filler = " ".join(rng.choices(WORDS, k=rng.randint(1, 5)))
        sentences.append(f"{filler.capitalize()} {names} {rng.choice(WORDS)}.")
    return title, " ".join(sentences)


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_any_sequence_of_updates_equals_a_rebuild(seed: int) -> None:
    rng = random.Random(seed)
    rows = {f"c{i}": _row(rng) for i in range(12)}
    graph = EntityGraph(((c, t, x) for c, (t, x) in rows.items()), revision=0)
    assert_same(graph, rows)
    next_id = len(rows)
    for _ in range(40):
        op = rng.random()
        if op < 0.35 or len(rows) < 4:  # a document of several chunks
            added = {f"c{next_id + i}": _row(rng) for i in range(rng.randint(1, 3))}
            next_id += len(added)
            rows.update(added)
            graph.add((c, t, x) for c, (t, x) in added.items())
        elif op < 0.65:  # a deleted document
            removed = rng.sample(sorted(rows), rng.randint(1, 3))
            for chunk_id in removed:
                del rows[chunk_id]
            graph.remove([*removed, "never-there"])
        else:  # a new version: some chunk IDs kept with new text, some gone, some new
            kept = rng.sample(sorted(rows), 2)
            stale = [kept.pop()]
            changed = {chunk_id: _row(rng) for chunk_id in kept}
            changed[f"c{next_id}"] = _row(rng)
            next_id += 1
            for chunk_id in stale:
                del rows[chunk_id]
            rows.update(changed)
            graph.remove(stale)
            graph.add((c, t, x) for c, (t, x) in changed.items())
        assert_same(graph, rows)


# -- the cache ------------------------------------------------------------------


class FakeStore:
    """The parts of a metadata store the graph cache reads, with a gate to hold builds."""

    def __init__(self, rows: dict[str, tuple[str, str]]) -> None:
        self.rows = dict(rows)
        self.revision = 1
        self.gate = threading.Event()
        self.gate.set()
        self.reading = threading.Event()
        self.fail = False

    def collection_revision(self, collection: str) -> int:
        return self.revision

    def chunk_ids(self, collection: str) -> list[str]:
        return sorted(self.rows)

    def get_chunks(self, collection: str, ids: Sequence[str]) -> dict[str, SimpleNamespace]:
        self.reading.set()
        assert self.gate.wait(10)
        if self.fail:
            raise RuntimeError("disk on fire")
        return {
            i: SimpleNamespace(text=self.rows[i][1], metadata=SimpleNamespace(document_title=t))
            for i in ids
            if i in self.rows
            for t in [self.rows[i][0]]
        }


BASE = {
    "album": ("Green (album)", "Green is an album by Steve Hillage on Virgin Records."),
    "hillage": ("Steve Hillage", "Steve Hillage wed Miquette Giraudy."),
    "virgin": ("Virgin Records", "Virgin Records is a label."),
}


def _lookup(cache: GraphIndexCache, seed: str = "album"):  # type: ignore[no-untyped-def]
    return cache.lookup("c", [(seed, 1.0)], max_entity_chunks=50, co_mention_weight=0.25)


def _write(
    cache: GraphIndexCache, store: FakeStore, added: dict[str, tuple[str, str]], removed=()
) -> None:  # type: ignore[no-untyped-def]
    """An engine write: one store write (one revision bump) recorded as a delta."""
    with cache.writing("c") as record:
        for chunk_id in removed:
            store.rows.pop(chunk_id, None)
        store.rows.update(added)
        store.revision += 1
        record(added=[(c, t, x) for c, (t, x) in added.items()], removed=list(removed))


def _expected(store: FakeStore, seed: str = "album") -> dict[str, float]:
    graph = EntityGraph(((c, t, x) for c, (t, x) in store.rows.items()), revision=0)
    return graph.neighbours([(seed, 1.0)], max_entity_chunks=50, co_mention_weight=0.25)[0]


def test_the_first_lookup_builds_and_waits() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    first = _lookup(cache)
    assert first.build_ms is not None and first.stale is False
    assert first.links == _expected(store) and first.graph_chunks == 3
    assert _lookup(cache).build_ms is None


def test_engine_writes_are_applied_as_deltas() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    _lookup(cache)
    _write(cache, store, {"bells": ("Tubular Bells", "Tubular Bells came out on Virgin Records.")})
    _write(cache, store, {}, removed=["hillage"])
    found = _lookup(cache)
    assert (found.build_ms, found.stale, found.graph_chunks) == (None, False, 3)
    assert found.links == _expected(store)
    assert cache._graphs["c"].revision == store.revision


def test_writes_before_any_graph_cost_nothing() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    _write(cache, store, {"x": ("X", "Text.")})
    assert cache._graphs == {} and cache._builds == {}


def test_a_foreign_write_is_served_stale_while_a_rebuild_runs() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    _lookup(cache)
    before = _expected(store)
    store.gate.clear()
    store.reading.clear()
    store.rows["bells"] = ("Tubular Bells", "Tubular Bells came out on Virgin Records.")
    store.revision += 1  # another process wrote
    stale = _lookup(cache)
    assert stale.stale is True and stale.build_ms is None and stale.links == before
    assert store.reading.wait(10)  # the rebuild is reading, the query did not wait for it
    store.gate.set()
    assert cache.wait(10)
    fresh = _lookup(cache)
    assert fresh.stale is False and fresh.links == _expected(store)


def test_engine_writes_during_a_build_are_replayed() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    store.gate.clear()
    cold = threading.Thread(target=_lookup, args=(cache,))
    cold.start()
    assert store.reading.wait(10)
    _write(cache, store, {"bells": ("Tubular Bells", "Tubular Bells came out on Virgin Records.")})
    _write(cache, store, {}, removed=["virgin"])
    store.gate.set()
    cold.join(10)
    assert cache.wait(10)
    found = _lookup(cache)
    assert found.stale is False and found.graph_chunks == 3
    assert found.links == _expected(store)


def test_a_foreign_write_during_a_build_leaves_it_stale_until_the_next_build() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    store.gate.clear()
    build = cache._start("c")
    assert build is not None and store.reading.wait(10)
    store.rows.pop("virgin")
    store.revision += 1  # another process, during the build
    store.gate.set()
    assert build.done.wait(10)
    assert cache._graphs["c"].revision == STALE
    _lookup(cache)  # starts the next build (it may already be done when this returns)
    assert cache.wait(10)
    found = _lookup(cache)
    assert found.stale is False and found.links == _expected(store)


def test_a_failed_first_build_raises_and_the_next_lookup_retries() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    store.fail = True
    with pytest.raises(RuntimeError, match="disk on fire"):
        _lookup(cache)
    store.fail = False
    assert _lookup(cache).links == _expected(store)


def test_evicting_during_a_build_drops_its_result() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    store.gate.clear()
    thread = cache.warm(["c"])
    assert store.reading.wait(10)
    cache.evict("c")
    store.gate.set()
    thread.join(10)
    assert cache._graphs == {}


def test_warm_builds_ahead_of_queries() -> None:
    store = FakeStore(BASE)
    cache = GraphIndexCache(store)  # type: ignore[arg-type]
    cache.warm(["c"]).join(10)
    assert _lookup(cache).build_ms is None
