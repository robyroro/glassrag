from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_engine
from rag_engine.core.models import RetrievalMode
from rag_engine.retrieval.routing import (
    QueryRouter,
    adaptive_cut,
    query_features,
    relevance_signal,
)


@pytest.mark.parametrize(
    ("query", "mode"),
    [
        ("ERR_CONN_RESET", RetrievalMode.SPARSE),
        ("upgrade to v1.2.3", RetrievalMode.SPARSE),
        ('"connection pool exhausted"', RetrievalMode.SPARSE),
        ("getUserById returns null", RetrievalMode.SPARSE),
        ("what causes glacier retreat", RetrievalMode.HYBRID),
        ("ERR_CONN_RESET when the proxy restarts during a long upload", RetrievalMode.HYBRID),
        ("covid", RetrievalMode.HYBRID),
        (" ".join(["word"] * 32), RetrievalMode.DENSE),
    ],
)
def test_router_rules(query: str, mode: RetrievalMode) -> None:
    decision = QueryRouter().route(query)
    assert decision.mode is mode
    assert decision.reason
    assert decision.features["words"] == len(query.replace('"', "").split())


def test_router_thresholds_and_features() -> None:
    assert QueryRouter(lookup_max_words=0).route("ERR_X").mode is RetrievalMode.HYBRID
    assert QueryRouter(long_query_words=3).route("a b c").mode is RetrievalMode.DENSE
    assert query_features("Is “exact phrase” here?") == {
        "words": 4,
        "identifiers": 0,
        "quoted": True,
    }
    assert query_features("the U.S. and HTTP/2")["identifiers"] == 2


def test_relevance_signal_prefers_the_strongest_stage() -> None:
    ids = ["a", "b", "c"]
    stages = {
        "sparse": {"a": 9.0, "b": 3.0},
        "dense": {"a": 0.9, "b": 0.8, "c": 0.1},
        "fusion": {"a": 0.03, "b": 0.02, "c": 0.01},
    }
    assert relevance_signal(ids, stages) == ("dense", [0.9, 0.8, 0.1])
    assert relevance_signal(ids, {"sparse": stages["sparse"]}) == ("sparse", [9.0, 3.0, 3.0])
    stage, values = relevance_signal(ids, {**stages, "rerank": {"a": 0.0, "b": 2.0, "c": -2.0}})  # type: ignore[misc]
    assert stage == "rerank" and values[0] == pytest.approx(0.5) and values[1] > values[0]
    assert relevance_signal(ids, {"fusion": stages["fusion"]}) is None


def test_adaptive_cut() -> None:
    values = [0.9, 0.85, 0.8, 0.3, 0.2, 0.1]
    assert adaptive_cut(values, ratio=0.5, min_k=1, max_k=5) == 3
    assert adaptive_cut(values, ratio=0.0, min_k=1, max_k=5) == 5
    assert adaptive_cut(values, ratio=1.0, min_k=2, max_k=5) == 2
    assert adaptive_cut(values, ratio=0.5, min_k=4, max_k=5) == 4
    assert adaptive_cut([0.5, 0.5, 0.5], ratio=0.9, min_k=1, max_k=3) == 3
    assert adaptive_cut([0.9], ratio=0.5, min_k=1, max_k=5) == 1
    # A reranked head need not be the maximum of the whole list.
    assert adaptive_cut([0.7, 0.9, 0.2, 0.1], ratio=0.5, min_k=1, max_k=4) == 2


def test_pipeline_routes_and_cuts(tmp_path: Path) -> None:
    engine = make_engine(
        tmp_path,
        retrieval={"mode": "auto", "top_k": 5, "adaptive_depth": {"enabled": True, "ratio": 0.9}},
    )
    try:
        engine.create_collection("c")
        for name, text in {
            "err.txt": "ERR_CONN_RESET happens when the proxy drops the connection.",
            "glacier.txt": "Glaciers retreat as summer temperatures rise.",
            "bees.txt": "Bees pollinate flowers in spring.",
            "pasta.txt": "Boil pasta in salted water.",
        }.items():
            engine.ingest_bytes("c", text.encode(), name)
        lookup = engine.retrieve("ERR_CONN_RESET", "c")
        routing = lookup.trace.stage("routing")
        assert routing is not None and routing.detail["chosen"] == "sparse"
        assert lookup.trace.mode is RetrievalMode.SPARSE
        natural = engine.retrieve("why do glaciers retreat", "c")
        assert natural.trace.mode is RetrievalMode.HYBRID
        depth = natural.trace.stage("adaptive_depth")
        assert depth is not None and depth.detail["signal"] == "dense"
        assert 1 <= len(natural.hits) == depth.detail["kept"] <= 5
        explicit = engine.retrieve("why do glaciers retreat", "c", mode="dense")
        assert explicit.trace.stage("routing") is None
    finally:
        engine.close()
