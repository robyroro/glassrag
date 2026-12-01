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
        {
            "name": "ndcg@10",
            "base": 0.6,
            "candidate": 0.65,
            "difference": 0.05,
            "higher_is_better": True,
        },
        {
            "name": "retrieval_latency_p50_ms",
            "base": 10.0,
            "candidate": 12.0,
            "difference": 2.0,
            "higher_is_better": False,
        },
        {
            "name": "retrieval_latency_p95_ms",
            "base": 20.0,
            "candidate": 25.0,
            "difference": 5.0,
            "higher_is_better": False,
        },
    ]
    assert comparison["skipped"] == 0
    assert comparison["partial"] == {"base": False, "candidate": False}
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


def scored(position: int, value: float) -> dict[str, Any]:
    return ok(position, {"ndcg@10": value})


ONE = [ok(0, {"ndcg@10": 0.5})]


def compare_values(pairs: list[tuple[float, float]], metric: str | None = None) -> dict[str, Any]:
    base = [scored(i, b) for i, (b, _) in enumerate(pairs)]
    candidate = [scored(i, c) for i, (_, c) in enumerate(pairs)]
    return compare_runs(run("b"), run("c"), base, candidate, ITEMS[: len(pairs)], metric)


def test_default_metric_falls_back_when_answers_have_no_reference_scores() -> None:
    params = {"mode": "sparse", "k_values": [1, 10], "answers": True}
    unreferenced = answer(1.0)
    del unreferenced["contains_answer"]
    results = [ok(0, {"ndcg@1": 1.0, "ndcg@10": 0.5}, answer=unreferenced)]
    comparison = compare_runs(
        run("b", params=params), run("c", params=params), results, results, ITEMS[:1]
    )
    assert comparison["metric"] == "ndcg@10"


def test_partial_runs_report_skipped_positions() -> None:
    candidate_results = [scored(0, 0.5), scored(1, 0.9)]
    candidate = run(
        "c", status="cancelled", aggregates={"partial": True, "retrieval": {}, "latency": {}}
    )
    comparison = compare_runs(run("b"), candidate, BASE_RESULTS, candidate_results, ITEMS)
    assert comparison["skipped"] == 4
    assert comparison["partial"] == {"base": False, "candidate": True}
    assert [q["item_id"] for q in comparison["questions"]["regressed"]] == ["q1"]
    assert [q["item_id"] for q in comparison["questions"]["improved"]] == ["q2"]
    missing = run("c", aggregates=None)
    assert compare_runs(run("b"), missing, ONE, ONE, ITEMS[:1])["partial"] == {
        "base": False,
        "candidate": False,
    }


def test_unchanged_threshold_applies_to_the_rounded_difference() -> None:
    comparison = compare_values([(0.5, 0.501), (0.5, 0.5009), (0.3, 0.3009999), (0.5, 0.4991)])
    questions = comparison["questions"]
    assert [q["item_id"] for q in questions["improved"]] == ["q1", "q3"]
    assert questions["improved"][1]["difference"] == 0.001
    assert [q["item_id"] for q in questions["unchanged"]] == ["q2", "q4"]


def test_no_negative_zero_in_differences() -> None:
    comparison = compare_values([(0.5, 0.49996)])
    entry = comparison["questions"]["unchanged"][0]
    assert str(entry["difference"]) == "0.0"
    flat = run("c", aggregates={"retrieval": {"ndcg@10": 0.59996}, "latency": {}})
    metrics = compare_runs(run("b"), flat, ONE, ONE, ITEMS[:1])["metrics"]
    assert str(metrics[0]["difference"]) == "0.0"


def test_lower_is_better_metrics_are_flagged() -> None:
    aggregates = {
        "retrieval": {"ndcg@10": 0.6},
        "answers": {"unsupported_rate": 0.1, "token_f1": 0.5, "contains_answer": 0.4},
        "latency": {},
    }
    comparison = compare_runs(
        run("b", aggregates=aggregates),
        run("c", aggregates=aggregates),
        ONE,
        ONE,
        ITEMS[:1],
    )
    flags = {m["name"]: m["higher_is_better"] for m in comparison["metrics"]}
    assert flags == {
        "contains_answer": True,
        "ndcg@10": True,
        "token_f1": True,
        "unsupported_rate": False,
    }


def test_questions_are_ordered_by_size_then_position() -> None:
    comparison = compare_values(
        [(1.0, 0.9), (1.0, 0.1), (0.2, 0.3), (0.0, 0.8), (1.0, 0.9), (0.5, 0.6)]
    )
    questions = comparison["questions"]
    assert [q["item_id"] for q in questions["regressed"]] == ["q2", "q1", "q5"]
    assert [q["item_id"] for q in questions["improved"]] == ["q4", "q3", "q6"]
    unchanged = compare_values([(0.5, 0.5), (0.1, 0.1), (0.9, 0.9)])["questions"]["unchanged"]
    assert [q["position"] for q in unchanged] == [0, 1, 2]


def test_metric_override_and_shared_k() -> None:
    results = [ok(0, {"ndcg@10": 1.0, "recall@10": 0.0}), ok(1, {"ndcg@10": 0.5, "recall@10": 1.0})]
    candidate_results = [
        ok(0, {"ndcg@10": 1.0, "recall@10": 1.0}),
        ok(1, {"ndcg@10": 0.5, "recall@10": 1.0}),
    ]
    comparison = compare_runs(
        run("b"), run("c"), results, candidate_results, ITEMS[:2], metric="recall@10"
    )
    assert comparison["metric"] == "recall@10"
    assert [q["item_id"] for q in comparison["questions"]["improved"]] == ["q1"]
    different = run("c", params={"mode": "sparse", "k_values": [5, 10, 20], "answers": False})
    assert compare_runs(run("b"), different, results, results, ITEMS[:2])["metric"] == "ndcg@10"
    shared_one = run("c", params={"mode": "sparse", "k_values": [1, 5], "answers": False})
    base = run("b", params={"mode": "sparse", "k_values": [1, 10], "answers": False})
    one = [ok(0, {"ndcg@1": 1.0})]
    assert compare_runs(base, shared_one, one, one, ITEMS[:1])["metric"] == "ndcg@1"


def test_compare_refuses_runs_without_a_shared_k() -> None:
    other = run("c", params={"mode": "sparse", "k_values": [3, 5], "answers": False})
    with pytest.raises(InvalidInputError, match="no k value in common"):
        compare_runs(run("b"), other, BASE_RESULTS, BASE_RESULTS, ITEMS)


def test_unusable_metric_errors_list_what_is_available() -> None:
    with pytest.raises(InvalidInputError, match="not scored per question; use one of: ndcg@10"):
        compare_runs(
            run("b"), run("c"), BASE_RESULTS, BASE_RESULTS, ITEMS, metric="citation_validity"
        )
    with pytest.raises(InvalidInputError, match="not available in both runs.*ndcg@10"):
        compare_runs(run("b"), run("c"), BASE_RESULTS, BASE_RESULTS, ITEMS, metric="ndcg@5")


def test_aggregate_answers_with_failed_item_and_missing_generation_latency() -> None:
    abstained = answer(0.0)
    abstained["generation_latency_ms"] = None
    results = [
        ok(0, {"ndcg@1": 1.0}, answer=answer(1.0, 50.0)),
        failed(1),
        ok(2, None, answer=abstained),
    ]
    aggregates = aggregate_results(results, answers=True, partial=False)
    assert aggregates["errors"] == 1 and aggregates["questions"] == 3
    assert aggregates["answers"]["answers"] == 2
    assert aggregates["answers"]["generation_latency"]["mean_ms"] == 50.0
    assert json.dumps(aggregates, allow_nan=False)


def test_questions_neither_run_reached_count_as_skipped() -> None:
    results = [scored(i, 0.5) for i in range(3)]
    comparison = compare_runs(run("b"), run("c"), results, results, ITEMS)
    assert comparison["skipped"] == 3
    assert [q["item_id"] for q in comparison["questions"]["unchanged"]] == ["q1", "q2", "q3"]


def test_comparing_against_a_run_where_every_question_failed() -> None:
    failures = [failed(i) for i in range(6)]
    comparison = compare_runs(run("b"), run("c"), BASE_RESULTS, failures, ITEMS)
    assert comparison["metric"] == "ndcg@10"
    questions = comparison["questions"]
    assert [q["item_id"] for q in questions["errors"]] == [f"q{i}" for i in range(1, 7)]
    assert not (questions["regressed"] or questions["improved"] or questions["unchanged"])
    assert comparison["unscored"] == 0 and comparison["skipped"] == 0
