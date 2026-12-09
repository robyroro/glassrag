from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine.engine import RAGEngine
from rag_engine.retrieval.graph import SCORE_KIND, EntityGraph, GraphExpander

ROWS = [
    ("album", "Green (album)", "Green is an album by Steve Hillage on Virgin Records."),
    ("hillage", "Steve Hillage", "Steve Hillage wed Miquette Giraudy."),
    ("virgin", "Virgin Records", "Virgin Records is a label."),
    ("bells", "Tubular Bells", "Tubular Bells came out on Virgin Records."),
    ("bees", "Bees", "Bees like flowers."),
]


def _graph() -> EntityGraph:
    return EntityGraph(ROWS, revision=7)


def test_graph_links_mentions_to_pages_about_them() -> None:
    graph = _graph()
    assert (graph.size, graph.revision) == (5, 7)
    links, used = graph.neighbours([("album", 1.0)], max_entity_chunks=50, co_mention_weight=0.0)
    # The album mentions Steve Hillage (df 2) and Virgin Records (df 3: its page, the album and
    # Tubular Bells). Tubular Bells only mentions Virgin Records too: a same-side link, weight 0.
    assert links == pytest.approx({"hillage": math.log1p(5 / 2), "virgin": math.log1p(5 / 3)})
    assert used == 2  # "green" is linked to the album alone and is not followed


def test_co_mentions_count_with_their_weight() -> None:
    links, _ = _graph().neighbours([("album", 1.0)], max_entity_chunks=50, co_mention_weight=0.5)
    assert links["bells"] == pytest.approx(0.5 * math.log1p(5 / 3))


def test_common_entities_are_not_followed() -> None:
    links, used = _graph().neighbours([("album", 1.0)], max_entity_chunks=2, co_mention_weight=0.5)
    assert set(links) == {"hillage"} and used == 1


def test_links_run_both_ways_and_seeds_are_not_neighbours() -> None:
    graph = _graph()
    links, _ = graph.neighbours([("hillage", 0.5)], max_entity_chunks=50, co_mention_weight=0.0)
    assert links == pytest.approx({"album": 0.5 * math.log1p(5 / 2)})
    links, _ = graph.neighbours(
        [("album", 1.0), ("hillage", 0.5)], max_entity_chunks=50, co_mention_weight=0.0
    )
    assert "album" not in links and "hillage" not in links
    assert graph.neighbours([("missing", 1.0)], max_entity_chunks=50, co_mention_weight=0.0) == (
        {},
        0,
    )


def test_equal_link_scores_are_stable_across_hash_seeds() -> None:
    script = """
from rag_engine.retrieval.graph import EntityGraph

rows = [
    ('seed', 'Start', 'Alpha. Bravo. Charlie. Delta. Echo. Foxtrot.'),
    ('a', 'First', 'Alpha. Bravo. Charlie.'),
    ('b', 'Second', 'Delta. Echo. Foxtrot.'),
    ('extra', 'Spare', 'Bravo. Echo.'),
]
rows.extend((f'extra-{i}', 'Spare', 'Charlie. Foxtrot.') for i in range(5))
graph = EntityGraph(rows, revision=1)
scores, _ = graph.neighbours([('seed', 1.0)], max_entity_chunks=50, co_mention_weight=0.25)
print(scores['a'], scores['b'])
"""
    outputs = [
        subprocess.check_output(  # noqa: S603 - fixed Python executable and script
            [sys.executable, "-c", script],
            env={**os.environ, "PYTHONHASHSEED": seed},
            text=True,
            timeout=30,
        ).strip()
        for seed in ("1", "2", "5", "6")
    ]
    assert len(set(outputs)) == 1
    score_a, score_b = map(float, outputs[0].split())
    assert score_a == score_b


# -- through the engine -------------------------------------------------------

DOCUMENTS = {
    "Green (album)": "Green is an album by Steve Hillage on Virgin Records.",
    "Steve Hillage": "Steve Hillage wed Miquette Giraudy, who played the synthesizer.",
    "Virgin Records": "Virgin Records is a British label.",
    "Tubular Bells": "Tubular Bells came out on Virgin Records.",
    "Bees": "Bees like flowers in spring.",
    "Pasta": "Boil pasta in salted water.",
}
QUESTION = "Which synthesizer player was married to the man behind the album Green?"


def _engine(tmp_path: Path, generator: FakeGenerator | None = None, **graph: object) -> RAGEngine:
    engine = make_engine(
        tmp_path,
        generator=generator,
        retrieval={
            "mode": "sparse",
            "top_k": 3,
            # The mechanism without the default gate and protection; tests that need them set them.
            "graph": {
                "enabled": True,
                "seed_k": 1,
                "expand_k": 1,
                "first_rank": 2,
                "min_about_link": 0,
                "protect_named": False,
                **graph,
            },
        },
    )
    engine.create_collection("c")
    for title, text in DOCUMENTS.items():
        engine.ingest_bytes(
            "c",
            text.encode(),
            f"{title}.txt",
            title=title,
            metadata={"kind": "music" if title != "Steve Hillage" else "people"},
            access_groups=["staff"] if title == "Steve Hillage" else None,
        )
    return engine


def _titles(result: object) -> list[str]:
    return [hit.chunk.metadata.document_title for hit in result.hits]  # type: ignore[attr-defined]


def test_graph_is_on_by_default_with_the_gate_and_protection(tmp_path: Path) -> None:
    engine = make_engine(tmp_path, retrieval={"mode": "sparse"})
    try:
        engine.create_collection("c")
        engine.ingest_bytes("c", b"Green is an album by Steve Hillage.", "a.txt", title="Green")
        stage = engine.retrieve("album Green", "c").trace.stage("graph")
        assert stage is not None
        assert stage.detail["min_about_link"] == 8 and stage.detail["protect_named"] is True
    finally:
        engine.close()


def test_graph_can_be_switched_per_request(tmp_path: Path) -> None:
    from rag_engine.core.models import RetrievalRequest

    engine = make_engine(
        tmp_path,
        retrieval={
            "mode": "sparse",
            "top_k": 3,
            "graph": {"enabled": False, "min_about_link": 0, "protect_named": False},
        },
    )
    try:
        engine.create_collection("c")
        for title, text in DOCUMENTS.items():
            engine.ingest_bytes("c", text.encode(), f"{title}.txt", title=title)
        assert engine.retrieve("album Green", "c").trace.stage("graph") is None
        on = engine.retrieve("album Green", "c", graph=True)
        assert on.trace.stage("graph") is not None
        assert _titles(on)[:2] == ["Green (album)", "Steve Hillage"]
        request = RetrievalRequest(query="album Green", collection="c", graph=True)
        assert engine.retrieve(request).trace.stage("graph") is not None
        assert engine.retrieve(request, graph=False).trace.stage("graph") is None
    finally:
        engine.close()
    enabled = _engine(tmp_path / "enabled")
    try:
        assert enabled.retrieve("album Green", "c", graph=False).trace.stage("graph") is None
        assert enabled.retrieve("album Green", "c").trace.stage("graph") is not None
    finally:
        enabled.close()


def test_graph_places_the_linked_page_second(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        result = engine.retrieve("album Green", "c")
        titles = _titles(result)
        # The album is the only lexical match; its best-linked page is placed right after it.
        assert titles[:2] == ["Green (album)", "Steve Hillage"]
        assert [hit.rank for hit in result.hits] == list(range(1, len(result.hits) + 1))
        assert {hit.score_kind for hit in result.hits} == {SCORE_KIND}
        assert "graph" in result.hits[1].stage_scores
        stage = result.trace.stage("graph")
        assert stage is not None
        assert stage.detail["seeds"] == 1 and stage.detail["neighbours"] >= 2
        assert [p["chunk_id"] for p in stage.detail["placed"]] == [result.hits[1].chunk.id]
        assert stage.detail["built"] is True and stage.detail["build_ms"] is not None
        assert stage.detail["graph_chunks"] == len(DOCUMENTS)
        assert result.trace.total_latency_ms >= stage.latency_ms
        assert stage.detail["stale"] is False
        again = engine.retrieve("album Green", "c")
        assert again.trace.stage("graph").detail["built"] is False  # type: ignore[union-attr]
        # The engine's own writes update the graph in place: no rebuild, nothing stale.
        engine.ingest_bytes("c", b"Hillage toured Japan.", "tour.txt", title="Tour")
        updated = engine.retrieve("album Green", "c").trace.stage("graph")
        assert updated is not None
        assert (updated.detail["built"], updated.detail["stale"]) == (False, False)
        assert updated.detail["graph_chunks"] == len(DOCUMENTS) + 1
    finally:
        engine.close()


def test_query_match_chooses_between_linked_pages(tmp_path: Path) -> None:
    from rag_engine.config import GraphSettings
    from rag_engine.core.models import RetrievalRequest

    engine = _engine(tmp_path)
    try:
        # The album alone, without graph expansion: the seed.
        base = engine.pipeline.retrieve(
            RetrievalRequest(query="album Green", collection="c", top_k=1)
        )
        # Pretend the question asked for a British label: only Virgin Records' page matches it.
        asked = base.model_copy(
            update={"trace": base.trace.model_copy(update={"processed_query": "British label"})}
        )
        request = RetrievalRequest(query="British label", collection="c")

        def placed(query_weight: float) -> str:
            expander = GraphExpander(
                cache=engine.graph_cache,
                store=engine.store,
                sparse=engine.sparse,
                settings=GraphSettings(
                    enabled=True,
                    seed_k=1,
                    expand_k=1,
                    query_weight=query_weight,
                    min_about_link=0,
                    protect_named=False,
                ),
            )
            result = expander.expand(request, asked, top_k=2)
            return result.hits[1].chunk.metadata.document_title

        # Steve Hillage is the rarer entity, so it wins on links alone; the query match flips it.
        assert placed(0.0) == "Steve Hillage"
        assert placed(1.0) == "Virgin Records"
    finally:
        engine.close()


def test_score_ids_equals_a_full_search(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        ids = engine.store.chunk_ids("c")
        full = {
            c.chunk_id: c.score for c in engine.sparse.retrieve("Virgin Records label", "c", 50)
        }
        subset = engine.sparse.score_ids("Virgin Records label", "c", ids[:3])
        assert subset == {cid: full[cid] for cid in ids[:3] if cid in full}
        assert engine.sparse.score_ids("", "c", ids) == {}
        assert engine.sparse.score_ids("Virgin", "c", []) == {}
    finally:
        engine.close()


def test_filters_and_access_groups_limit_neighbours(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        hidden = engine.retrieve("album Green", "c", access_groups=frozenset({"guests"}))
        assert "Steve Hillage" not in _titles(hidden)
        visible = engine.retrieve("album Green", "c", access_groups=frozenset({"staff"}))
        assert _titles(visible)[1] == "Steve Hillage"
        filtered = engine.retrieve("album Green", "c", filters={"kind": "music"})
        assert "Steve Hillage" not in _titles(filtered)
        assert _titles(filtered)[1] == "Virgin Records"  # the next linked page
    finally:
        engine.close()


def test_no_seed_or_no_neighbour_leaves_the_result_unchanged(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        nothing = engine.retrieve("zebra quantum", "c")
        assert nothing.hits == ()
        assert nothing.trace.stage("graph").detail["placed"] == []  # type: ignore[union-attr]
        lonely = engine.retrieve("pasta salted water", "c")
        assert _titles(lonely)[0] == "Pasta"
        assert lonely.trace.stage("graph").detail["placed"] == []  # type: ignore[union-attr]
        assert {hit.score_kind for hit in lonely.hits} == {"bm25"}
    finally:
        engine.close()


def test_graph_composes_with_multi_step(tmp_path: Path) -> None:
    engine = _engine(tmp_path, FakeGenerator("NONE"))
    try:
        result = engine.retrieve("album Green", "c", multi_step=True)
        names = [stage.name for stage in result.trace.stages]
        assert names[-2:] == ["multi_step", "graph"]
        assert _titles(result)[:2] == ["Green (album)", "Steve Hillage"]
    finally:
        engine.close()


def test_deleting_a_collection_drops_its_graph(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        engine.retrieve("album Green", "c")
        engine.delete_collection("c")
        assert engine.graph_cache._graphs == {}
    finally:
        engine.close()


def test_a_neighbour_already_among_the_hits_moves_up() -> None:
    from rag_engine.core.models import ChunkMetadata, DocumentChunk, RetrievedChunk, SourceLocation
    from rag_engine.retrieval.graph import _Neighbour

    def hit(chunk_id: str, rank: int, kind: str = "bm25") -> RetrievedChunk:
        metadata = ChunkMetadata.model_construct(document_id=chunk_id, document_title=chunk_id,
                                                 location=SourceLocation.model_construct())  # fmt: skip
        chunk = DocumentChunk.model_construct(
            id=chunk_id, collection="c", text="", metadata=metadata
        )
        return RetrievedChunk(chunk=chunk, rank=rank, score=1.0, score_kind=kind,
                              stage_scores={"sparse": 1.0})  # fmt: skip

    hits = [hit(c, i) for i, c in enumerate("abcd", start=1)]
    linked = hit("d", 1, "graph").model_copy(update={"stage_scores": {"graph": 2.0}})
    placed = GraphExpander._place(hits, [(_Neighbour("d", 2.0, 0.0, 1.0), linked)], top_k=4)
    assert [h.chunk.id for h in placed] == ["a", "d", "b", "c"]
    assert placed[1].stage_scores == {"sparse": 1.0, "graph": 2.0}
    assert [h.score for h in placed] == [1.0, 0.5, 1 / 3, 0.25]


def _hits(ids: str) -> list:  # type: ignore[type-arg]
    from rag_engine.core.models import ChunkMetadata, DocumentChunk, RetrievedChunk, SourceLocation

    hits = []
    for rank, chunk_id in enumerate(ids, start=1):
        metadata = ChunkMetadata.model_construct(document_id=chunk_id, document_title=chunk_id,
                                                 location=SourceLocation.model_construct())  # fmt: skip
        chunk = DocumentChunk.model_construct(
            id=chunk_id, collection="c", text="", metadata=metadata
        )
        hits.append(RetrievedChunk(chunk=chunk, rank=rank, score=1.0, score_kind="bm25",
                                   stage_scores={"sparse": 1.0}))  # fmt: skip
    return hits


def test_placement_from_a_later_rank_keeps_the_first_hits() -> None:
    from rag_engine.retrieval.graph import _Neighbour

    hits = _hits("abcdef")
    placed = [(_Neighbour(h.chunk.id, 1.0, 0.0, 1.0), h) for h in _hits("xy")]
    ids = [h.chunk.id for h in GraphExpander._place(hits, placed, 8, first_rank=4)]
    assert ids == ["a", "b", "c", "x", "d", "y", "e", "f"]
    ids = [h.chunk.id for h in GraphExpander._place(hits, placed, 8)]
    assert ids == ["a", "x", "b", "y", "c", "d", "e", "f"]  # first_rank 2, as before
    # A neighbour already above first_rank keeps its place; one further down moves up.
    linked = [(_Neighbour(h.chunk.id, 1.0, 0.0, 1.0), h) for h in _hits("be")]
    ids = [h.chunk.id for h in GraphExpander._place(hits, linked, 6, first_rank=3)]
    assert ids == ["a", "b", "e", "c", "d", "f"]


def test_placement_fits_within_top_k() -> None:
    from rag_engine.retrieval.graph import _Neighbour

    hits = _hits("abcdef")
    one = [(_Neighbour("x", 1.0, 0.0, 1.0), _hits("x")[0])]
    two = [(_Neighbour(h.chunk.id, 1.0, 0.0, 1.0), h) for h in _hits("xy")]
    assert [h.chunk.id for h in GraphExpander._place(hits, one, 5, first_rank=6)] == list("abcdx")
    assert [h.chunk.id for h in GraphExpander._place(hits, two, 5, first_rank=6)] == list("abxcy")
    assert [h.chunk.id for h in GraphExpander._place(hits, one, 10, first_rank=6)][5] == "x"


def test_protected_placement_keeps_named_hits() -> None:
    from rag_engine.retrieval.graph import _Neighbour

    def named(ids: str):  # type: ignore[no-untyped-def]
        return lambda hit: hit.chunk.id in ids

    hits = _hits("abcde")
    one = [(_Neighbour("x", 1.0, 0.0, 1.0), _hits("x")[0])]

    def place(hits: list, top_k: int, first_rank: int, ids: str | None) -> str:  # type: ignore[type-arg]
        protect = named(ids) if ids is not None else None
        placed = GraphExpander._place(hits, one, top_k, first_rank=first_rank, named=protect)
        return "".join(h.chunk.id for h in placed)

    # Today x takes rank 5 and pushes e out; a named e stays and x is not placed.
    assert place(hits, 5, 6, None) == "abcdx"
    assert place(hits, 5, 6, "e") == "abcde"
    # With room from first_rank on, the lowest unnamed hit gives way instead.
    assert place(hits, 5, 3, "e") == "abxce"
    # Nothing named: today's placement.
    assert place(hits, 5, 3, "") == "abxcd"
    # A named placed chunk is kept like a named hit; hits beyond top_k are never pulled up.
    assert place(_hits("abcdef"), 5, 6, "xf") == "abcdx"


def test_protect_named_keeps_the_page_the_question_names(tmp_path: Path) -> None:
    def expand(protect: bool) -> tuple[list[str], dict[str, object]]:
        engine = _engine(tmp_path / str(protect), first_rank=6, protect_named=protect)
        try:
            result = engine.retrieve("album Green or Bees", "c", top_k=2)
        finally:
            engine.close()
        stage = result.trace.stage("graph")
        assert stage is not None and stage.detail["protect_named"] is protect
        return _titles(result), stage.detail

    # Without protection the linked Steve Hillage page pushes out Bees, which the question names.
    titles, detail = expand(False)
    assert titles == ["Green (album)", "Steve Hillage"]
    assert (detail["named"], detail["unplaced"], len(detail["placed"])) == (0, 0, 1)  # type: ignore[arg-type]
    # With it the hits come back unchanged: both name pages the question names.
    titles, detail = expand(True)
    assert titles == ["Green (album)", "Bees"]
    assert (detail["named"], detail["unplaced"], detail["placed"]) == (2, 1, [])


def test_min_query_ratio_drops_linked_chunks_that_miss_the_question(tmp_path: Path) -> None:
    from rag_engine.config import GraphSettings
    from rag_engine.core.models import RetrievalRequest

    engine = _engine(tmp_path)
    try:
        base = engine.pipeline.retrieve(
            RetrievalRequest(query="album Green", collection="c", top_k=1)
        )

        def expand(query: str, ratio: float) -> tuple[list[str], int]:
            asked = base.model_copy(
                update={"trace": base.trace.model_copy(update={"processed_query": query})}
            )
            expander = GraphExpander(
                cache=engine.graph_cache,
                store=engine.store,
                sparse=engine.sparse,
                settings=GraphSettings(
                    enabled=True,
                    seed_k=1,
                    expand_k=2,
                    min_query_ratio=ratio,
                    min_about_link=0,
                    protect_named=False,
                ),
            )
            result = expander.expand(RetrievalRequest(query=query, collection="c"), asked, top_k=3)
            stage = result.trace.stage("graph")
            assert stage is not None and stage.detail["min_query_ratio"] == ratio
            return _titles(result), stage.detail["below_ratio"]

        # The album matches "album": the Steve Hillage page, which matches nothing, is dropped,
        # Virgin Records' page ("a British label") stays.
        titles, dropped = expand("album label", 0.0)
        assert titles == ["Green (album)", "Virgin Records", "Steve Hillage"] and dropped == 0
        titles, dropped = expand("album label", 0.01)
        assert titles == ["Green (album)", "Virgin Records"] and dropped >= 1
        # A top hit without a BM25 score for the query sets no threshold.
        assert expand("British label", 1.0)[1] == 0
    finally:
        engine.close()


def test_min_about_link_drops_chunks_linked_only_by_co_mentions(tmp_path: Path) -> None:
    def expand(threshold: float) -> tuple[list[str], dict[str, object]]:
        engine = _engine(tmp_path / str(threshold), expand_k=3, min_about_link=threshold)
        try:
            result = engine.retrieve("album Green", "c", top_k=4)
        finally:
            engine.close()
        stage = result.trace.stage("graph")
        assert stage is not None and stage.detail["min_about_link"] == threshold
        return _titles(result), stage.detail

    # Without the gate Tubular Bells, which only co-mentions Virgin Records with the album, is
    # placed too; the gate keeps the pages the album mentions (about links).
    titles, detail = expand(0.0)
    assert "Tubular Bells" in titles and detail["below_about"] == 0
    assert all("about" not in p for p in detail["placed"])  # type: ignore[union-attr]
    titles, detail = expand(0.01)
    assert "Tubular Bells" not in titles and detail["below_about"] == 1
    assert {"Steve Hillage", "Virgin Records"} <= set(titles)
    assert all(p["about"] > 0.01 for p in detail["placed"])  # type: ignore[union-attr,index]
    # A threshold no link reaches places nothing: the hits come back unchanged.
    titles, detail = expand(99.0)
    assert detail["placed"] == [] and detail["below_about"] == 3
    assert titles[0] == "Green (album)"


def test_warm_graphs_builds_ahead_of_the_first_query(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        thread = engine.warm_graphs()
        assert thread is not None
        thread.join(10)
        stage = engine.retrieve("album Green", "c").trace.stage("graph")
        assert stage is not None and stage.detail["built"] is False
    finally:
        engine.close()
    off = make_engine(tmp_path / "off", retrieval={"graph": {"enabled": False}})
    try:
        assert off.warm_graphs() is None
    finally:
        off.close()


def test_the_api_warms_graphs_on_start(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from rag_engine.api.app import create_app

    engine = _engine(tmp_path)
    try:
        with TestClient(create_app(engine=engine)):
            deadline = time.monotonic() + 10
            while "c" not in engine.graph_cache._graphs and time.monotonic() < deadline:
                time.sleep(0.01)
            assert "c" in engine.graph_cache._graphs
    finally:
        engine.close()
