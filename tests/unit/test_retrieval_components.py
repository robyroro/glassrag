from __future__ import annotations

import math

import numpy as np
import pytest

from rag_engine.core.models import Candidate, DistanceMetric
from rag_engine.core.protocols import VectorRecord
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.retrieval.fusion import convex_combination, reciprocal_rank_fusion
from rag_engine.retrieval.lexical import LexicalTokenizer, build_tokenizer
from rag_engine.retrieval.query import QueryProcessor
from rag_engine.storage.vectors import InMemoryVectorStore, payload_matches


def cands(*ids: str) -> list[Candidate]:
    return [Candidate(chunk_id=c, score=1.0 / i, rank=i) for i, c in enumerate(ids, 1)]


class TestLexicalTokenizer:
    def test_identifiers_are_kept_whole_and_split(self) -> None:
        terms = LexicalTokenizer().tokenize("ERR_CONNECTION_RESET on v1.2.3 via HTTP/2 in C++")
        for expected in (
            "err_connection_reset",
            "err",
            "connection",
            "reset",
            "v1.2.3",
            "http/2",
            "c++",
        ):
            assert expected in terms

    def test_camel_case_parts(self) -> None:
        assert {"getusername", "get", "user", "name"} <= set(
            LexicalTokenizer().tokenize("getUserName")
        )

    def test_split_can_be_disabled(self) -> None:
        assert LexicalTokenizer(split_identifiers=False).tokenize("ERR_X") == ["err_x"]

    def test_casefold_and_nfkc(self) -> None:
        assert LexicalTokenizer().tokenize("STRASSE Straße ＡＢＣ") == ["strasse", "strasse", "abc"]

    def test_cjk_bigrams(self) -> None:
        assert LexicalTokenizer().tokenize("東京大学") == ["東京", "京大", "大学"]

    def test_stopwords(self) -> None:
        assert build_tokenizer(stopwords="english", split_identifiers=True).tokenize("the cat") == [
            "cat"
        ]


class TestFusion:
    def test_rrf_scores(self) -> None:
        fused = reciprocal_rank_fusion({"a": cands("x", "y"), "b": cands("y", "z")}, k=60)
        scores = {c.chunk_id: c.score for c in fused}
        assert scores["y"] == pytest.approx(1 / 62 + 1 / 61)
        assert scores["x"] == pytest.approx(1 / 61)
        assert [c.chunk_id for c in fused][0] == "y"
        assert [c.rank for c in fused] == [1, 2, 3]

    def test_rrf_weights_and_zero_weight(self) -> None:
        fused = reciprocal_rank_fusion(
            {"a": cands("x"), "b": cands("y")}, weights={"a": 0.0, "b": 1.0}
        )
        assert [c.chunk_id for c in fused] == ["y"]

    def test_ties_are_deterministic(self) -> None:
        one = reciprocal_rank_fusion({"a": cands("q", "p"), "b": cands("p", "q")})
        two = reciprocal_rank_fusion({"b": cands("p", "q"), "a": cands("q", "p")})
        assert [c.chunk_id for c in one] == [c.chunk_id for c in two] == ["p", "q"]

    def test_convex_combination_normalizes(self) -> None:
        a = [
            Candidate(chunk_id="x", score=10.0, rank=1),
            Candidate(chunk_id="y", score=0.0, rank=2),
        ]
        b = [Candidate(chunk_id="y", score=0.9, rank=1), Candidate(chunk_id="x", score=0.1, rank=2)]
        fused = convex_combination({"a": a, "b": b}, weights={"a": 0.3, "b": 0.7})
        assert [c.chunk_id for c in fused] == ["y", "x"]
        assert fused[0].score == pytest.approx(0.7)


class TestMemoryVectorStore:
    def test_metrics_filters_and_isolation(self) -> None:
        store = InMemoryVectorStore()
        store.create_collection("a", 2, DistanceMetric.COSINE)
        store.create_collection("b", 2, DistanceMetric.EUCLIDEAN)
        vec = lambda *v: np.array(v, dtype=np.float32)  # noqa: E731
        store.upsert(
            "a",
            [
                VectorRecord("1", vec(1, 0), {"user": {"lang": "en"}}),
                VectorRecord("2", vec(0, 1), {"user": {"lang": "fr"}}),
            ],
        )
        store.upsert("b", [VectorRecord("3", vec(1, 0)), VectorRecord("4", vec(5, 5))])
        assert store.search("a", vec(1, 0.1), 5)[0][0] == "1"
        assert [i for i, _ in store.search("a", vec(1, 0), 5, {"lang": "fr"})] == ["2"]
        assert [i for i, _ in store.search("b", vec(1, 0), 5)] == ["3", "4"]  # nearest first
        store.delete("a", ["1"])
        assert store.count("a") == 1 and store.count("b") == 2

    def test_payload_matching_distinguishes_bool_and_int(self) -> None:
        assert payload_matches({"user": {"flag": True}}, {"flag": True})
        assert not payload_matches({"user": {"flag": 1}}, {"flag": True})
        assert payload_matches({"user": {"n": 2}}, {"n": [1, 2]})
        assert payload_matches({"document_id": "d"}, {"document_id": "d"})


def test_hashing_embedder_is_deterministic_and_normalized() -> None:
    embedder = HashingEmbedder(64)
    a = embedder.embed_query("vector search")
    assert np.allclose(a, embedder.embed_documents(["vector search"])[0])
    assert math.isclose(float(np.linalg.norm(a)), 1.0, rel_tol=1e-5)
    assert embedder.embed_documents([]).shape == (0, 64)


def test_query_processor_normalizes_and_rejects_empty() -> None:
    processed = QueryProcessor().process("  what\tis\x00 BM25?  ")
    assert processed.text == "what is BM25?"
    assert processed.applied == ("normalize",)
    from rag_engine.core.errors import InvalidInputError

    with pytest.raises(InvalidInputError):
        QueryProcessor().process(" \x01 ")
