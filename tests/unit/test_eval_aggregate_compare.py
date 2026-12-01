"""Aggregating per-question results and comparing two runs."""

from __future__ import annotations

import json
from typing import Any

import pytest

from rag_engine.core.errors import InvalidInputError
from rag_engine.evaluation.aggregate import aggregate_results
from rag_engine.evaluation.compare import compare_runs, is_question_metric


def ok(
    position: int,
    metrics: dict[str, float] | None,
    latency: float = 10.0,
    answer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "position": position,
        "item_id": f"q{position + 1}",
        "metrics": metrics,
        "retrieval_latency_ms": latency,
        "stage_latency_ms": {"sparse": latency / 2},
    }
    if answer is not None:
        result["answer"] = answer
    return result


def failed(position: int) -> dict[str, Any]:
    return {
        "position": position,
        "item_id": f"q{position + 1}",
        "error": {"code": "generation_error", "message": "fake: the model timed out"},
    }


def answer(contains: float, latency: float = 100.0) -> dict[str, Any]:
    return {
        "status": "answered",
        "text": "x",
        "answerable": True,
        "valid_citations": 1,
        "invalid_citations": 0,
        "context_tokens": 10,
        "citation_lexical_support": [0.8],
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "generation_latency_ms": latency,
        "exact_match": 0.0,
        "token_f1": 0.5,
        "contains_answer": contains,
    }


def test_aggregate_retrieval_results() -> None:
    results = [
        ok(0, {"ndcg@10": 1.0, "recall@10": 1.0}, 10.0),
        ok(1, {"ndcg@10": 0.5, "recall@10": 0.0}, 20.0),
        ok(2, None, 30.0),
        failed(3),
    ]
    aggregates = aggregate_results(results, answers=False, partial=False)
    assert aggregates["questions"] == 4 and aggregates["judged"] == 2
    assert aggregates["errors"] == 1 and aggregates["partial"] is False
    assert aggregates["retrieval"] == {"ndcg@10": 0.75, "recall@10": 0.5}
    assert aggregates["latency"]["retrieval_total"]["mean_ms"] == 20.0
    assert aggregates["latency"]["sparse"]["max_ms"] == 15.0
    assert "answers" not in aggregates


def test_aggregate_answer_results() -> None:
    results = [
        ok(0, {"ndcg@1": 1.0}, answer=answer(1.0)),
        ok(1, {"ndcg@1": 0.0}, answer=answer(0.0, 300.0)),
    ]
    aggregates = aggregate_results(results, answers=True, partial=True)
    assert aggregates["partial"] is True
    assert aggregates["answers"]["contains_answer"] == 0.5
    assert aggregates["answers"]["generation_latency"]["mean_ms"] == 200.0
    assert aggregate_results([], answers=True, partial=False)["answers"]["answers"] == 0


ITEMS = [{"id": f"q{i + 1}", "question": f"question {i + 1}"} for i in range(6)]


def run(run_id: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": run_id,
        "set_id": "s1",
        "status": "completed",
        "params": {"mode": "sparse", "k_values": [1, 10], "answers": False},
        "snapshot": {"collection_revision": 4, "embedding": {"model": "m"}},
        "aggregates": {
            "retrieval": {"ndcg@10": 0.6},
            "latency": {"retrieval_total": {"p50_ms": 10.0, "p95_ms": 20.0}},
        },
    }
    return base | fields


BASE_RESULTS = [
    ok(0, {"ndcg@10": 1.0}),
    ok(1, {"ndcg@10": 0.2}),
    ok(2, {"ndcg@10": 0.6}),
    ok(3, {"ndcg@10": 0.9}),
    ok(4, None),
    ok(5, {"ndcg@10": 0.8}),
]
CANDIDATE_RESULTS = [
    ok(0, {"ndcg@10": 0.5}),
    ok(1, {"ndcg@10": 0.9}),
    ok(2, {"ndcg@10": 0.6005}),
    failed(3),
    ok(4, None),
    ok(5, {"ndcg@10": 0.7}),
]


def test_compare_classifies_questions_and_lists_changes() -> None:
    candidate = run(
        "c",
        params={"mode": "hybrid", "k_values": [1, 10], "answers": False},
        snapshot={"collection_revision": 5, "embedding": {"model": "m"}},
        aggregates={
            "retrieval": {"ndcg@10": 0.65},
            "latency": {"retrieval_total": {"p50_ms": 12.0, "p95_ms": 25.0}},
        },
    )
    comparison = compare_runs(run("b"), candidate, BASE_RESULTS, CANDIDATE_RESULTS, ITEMS)
    assert comparison["metric"] == "ndcg@10"
    questions = comparison["questions"]
    assert [q["item_id"] for q in questions["regressed"]] == ["q1", "q6"]
    assert questions["regressed"][0] == {
        "position": 0,
        "item_id": "q1",
        "question": "question 1",
        "base": 1.0,
        "candidate": 0.5,
        "difference": -0.5,
    }
    assert [q["item_id"] for q in questions["improved"]] == ["q2"]
    assert [q["item_id"] for q in questions["unchanged"]] == ["q3"]
    assert [q["item_id"] for q in questions["errors"]] == ["q4"]
    assert questions["errors"][0]["candidate_error"]["code"] == "generation_error"
    assert comparison["unscored"] == 1
    assert comparison["metrics"] == [
        {"name": "ndcg@10", "base": 0.6, "candidate": 0.65, "difference": 0.05},
        {"name": "retrieval_latency_p50_ms", "base": 10.0, "candidate": 12.0, "difference": 2.0},
        {"name": "retrieval_latency_p95_ms", "base": 20.0, "candidate": 25.0, "difference": 5.0},
    ]
    assert comparison["snapshot_changes"] == [
        {"field": "collection_revision", "base": 4, "candidate": 5}
    ]
    assert comparison["parameter_changes"] == [
        {"field": "mode", "base": "sparse", "candidate": "hybrid"}
    ]


def test_compare_defaults_to_contains_answer_when_both_scored_answers() -> None:
    params = {"mode": "sparse", "k_values": [1], "answers": True}
    base = [ok(0, {"ndcg@1": 1.0}, answer=answer(1.0))]
    candidate = [ok(0, {"ndcg@1": 1.0}, answer=answer(0.0))]
    comparison = compare_runs(
        run("b", params=params), run("c", params=params), base, candidate, ITEMS[:1]
    )
    assert comparison["metric"] == "contains_answer"
    assert [q["item_id"] for q in comparison["questions"]["regressed"]] == ["q1"]


def test_compare_refuses_runs_it_cannot_compare() -> None:
    with pytest.raises(InvalidInputError, match="same evaluation set"):
        compare_runs(run("b"), run("c", set_id="s2"), BASE_RESULTS, BASE_RESULTS, ITEMS)
    with pytest.raises(InvalidInputError, match="has not finished"):
        compare_runs(run("b"), run("c", status="running"), BASE_RESULTS, BASE_RESULTS, ITEMS)
    with pytest.raises(InvalidInputError, match="not available in both runs"):
        compare_runs(run("b"), run("c"), BASE_RESULTS, BASE_RESULTS, ITEMS, metric="ndcg@5")


def test_question_metrics() -> None:
    assert is_question_metric("ndcg@10") and is_question_metric("contains_answer")
    assert not is_question_metric("citation_validity") and not is_question_metric("ndcg")


def test_aggregates_are_strict_json() -> None:
    empty = aggregate_results([], answers=True, partial=False)
    assert json.dumps(empty, allow_nan=False)
    only_errors = aggregate_results([failed(0)], answers=True, partial=False)
    assert json.dumps(only_errors, allow_nan=False)
    unjudged = aggregate_results([ok(0, None)], answers=False, partial=False)
    assert json.dumps(unjudged, allow_nan=False)
