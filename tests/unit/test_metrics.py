from __future__ import annotations

import math

import pytest

from rag_engine.evaluation.metrics import (
    answer_contains,
    exact_match,
    hit_rate_at_k,
    latency_summary,
    ndcg_at_k,
    normalize_answer,
    percentile,
    precision_at_k,
    recall_at_k,
    reciprocal_rank_at_k,
    retrieval_metrics,
    token_f1,
)

QRELS = {"a": 1, "b": 2, "c": 0}


def test_recall_precision_mrr_hit() -> None:
    ranked = ["x", "b", "a", "y"]
    assert recall_at_k(ranked, QRELS, 2) == 0.5
    assert recall_at_k(ranked, QRELS, 3) == 1.0
    assert precision_at_k(ranked, QRELS, 4) == 0.5
    assert reciprocal_rank_at_k(ranked, QRELS, 10) == 0.5
    assert reciprocal_rank_at_k(ranked, QRELS, 1) == 0.0
    assert hit_rate_at_k(ranked, QRELS, 1) == 0.0
    assert hit_rate_at_k(ranked, QRELS, 2) == 1.0


def test_ndcg_matches_hand_computation() -> None:
    ranked = ["a", "b"]
    dcg = (2**1 - 1) / math.log2(2) + (2**2 - 1) / math.log2(3)
    ideal = (2**2 - 1) / math.log2(2) + (2**1 - 1) / math.log2(3)
    assert ndcg_at_k(ranked, QRELS, 2) == pytest.approx(dcg / ideal)
    assert ndcg_at_k(["b", "a"], QRELS, 2) == pytest.approx(1.0)
    assert ndcg_at_k(["x"], {"x": 0}, 1) == 0.0


def test_no_relevant_documents() -> None:
    assert recall_at_k(["a"], {}, 1) == 0.0
    assert retrieval_metrics([], QRELS, [1])["mrr@1"] == 0.0


def test_answer_metrics() -> None:
    assert normalize_answer("The  Answer!") == "answer"
    assert exact_match("the answer", ["Answer"]) == 1.0
    assert token_f1("port 5432 is used", ["5432"]) == pytest.approx(2 * (1 / 4) * 1 / (1 / 4 + 1))
    assert answer_contains("It is RFC 7636 [1].", ["RFC 7636"]) == 1.0
    assert answer_contains("It is RFC 76361.", ["RFC 7636"]) == 0.0
    assert exact_match("x", []) == 0.0


def test_percentile() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([5], 95) == 5
    assert math.isnan(percentile([], 50))


def test_latency_summary() -> None:
    assert latency_summary([]) == {}
    assert latency_summary([1.0, 2.0, 3.0, 4.0]) == {
        "mean_ms": 2.5,
        "p50_ms": 2.5,
        "p95_ms": 3.85,
        "max_ms": 4.0,
    }


def test_complete_at_k_needs_every_relevant_document() -> None:
    from rag_engine.evaluation.metrics import complete_at_k

    qrels = {"a": 1, "b": 2, "c": 0}
    assert complete_at_k(["a", "x", "b"], qrels, 3) == 1.0
    assert complete_at_k(["a", "x", "b"], qrels, 2) == 0.0
    assert complete_at_k(["a"], {"a": 0}, 1) == 0.0  # nothing relevant: never complete
