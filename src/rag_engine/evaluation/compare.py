"""Compare two runs of one evaluation set.

Questions are classified on one per-question metric; aggregate metrics, snapshots and parameters
are diffed so a reader can tell whether the collection, the models or only the settings changed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.core.errors import InvalidInputError

ANSWER_METRICS = (
    "exact_match",
    "token_f1",
    "contains_answer",
    "contains_answer_when_answered",
    "citation_validity",
    "mean_citation_lexical_support",
    "low_support_citation_rate",
    "entailed_citation_rate",
    "unsupported_rate",
    "false_abstention_rate",
    "correct_abstention_rate",
)
QUESTION_ANSWER_METRICS = ("exact_match", "token_f1", "contains_answer")
UNCHANGED_BELOW = 0.001
LOWER_IS_BETTER = frozenset(
    {
        "retrieval_latency_p50_ms",
        "retrieval_latency_p95_ms",
        "low_support_citation_rate",
        "unsupported_rate",
        "false_abstention_rate",
    }
)
_RETRIEVAL_METRIC = re.compile(r"^(recall|precision|mrr|ndcg|hit_rate)@\d+$")
_ACTIVE = ("queued", "running")


def is_question_metric(name: str) -> bool:
    """Whether ``name`` is scored per question (and can sort results or classify questions)."""
    return bool(_RETRIEVAL_METRIC.match(name)) or name in QUESTION_ANSWER_METRICS


def question_value(result: Mapping[str, Any], metric: str) -> float | None:
    """The question's score on ``metric``; None means it was not scored on that metric."""
    if metric in QUESTION_ANSWER_METRICS:
        value = (result.get("answer") or {}).get(metric)
    else:
        value = (result.get("metrics") or {}).get(metric)
    return None if value is None else float(value)


def available_metrics(results: Sequence[Mapping[str, Any]]) -> set[str]:
    """The per-question metrics that at least one of ``results`` carries."""
    names: set[str] = set()
    for r in results:
        names.update((r.get("metrics") or {}).keys())
        names.update(m for m in QUESTION_ANSWER_METRICS if m in (r.get("answer") or {}))
    return names


def _flatten(value: Mapping[str, Any] | None, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, item in (value or {}).items():
        name = f"{prefix}{key}"
        if isinstance(item, Mapping):
            flat.update(_flatten(item, f"{name}."))
        else:
            flat[name] = item
    return flat


def _changes(
    base: Mapping[str, Any] | None, candidate: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    # A missing key and an explicit None compare equal; snapshots have a fixed shape.
    b, c = _flatten(base), _flatten(candidate)
    return [
        {"field": key, "base": b.get(key), "candidate": c.get(key)}
        for key in sorted(b.keys() | c.keys())
        if b.get(key) != c.get(key)
    ]


def _aggregate_values(aggregates: Mapping[str, Any] | None) -> dict[str, float]:
    aggregates = aggregates or {}
    values: dict[str, float] = dict(aggregates.get("retrieval", {}))
    answers = aggregates.get("answers") or {}
    values.update({m: answers[m] for m in ANSWER_METRICS if answers.get(m) is not None})
    latency = aggregates.get("latency", {}).get("retrieval_total", {})
    for key in ("p50_ms", "p95_ms"):
        if key in latency:
            values[f"retrieval_latency_{key}"] = latency[key]
    return values


def _default_metric(
    base: Mapping[str, Any],
    candidate: Mapping[str, Any],
    available: set[str],
) -> str:
    if (
        base["params"].get("answers")
        and candidate["params"].get("answers")
        and "contains_answer" in available
    ):
        return "contains_answer"
    common = set(base["params"]["k_values"]) & set(candidate["params"]["k_values"])
    if not common:
        raise InvalidInputError("the two runs have no k value in common; choose one with metric=")
    return f"ndcg@{max(common)}"


def compare_runs(
    base: Mapping[str, Any],
    candidate: Mapping[str, Any],
    base_results: Sequence[Mapping[str, Any]],
    candidate_results: Sequence[Mapping[str, Any]],
    items: Sequence[Mapping[str, Any]],
    metric: str | None = None,
) -> dict[str, Any]:
    if base["set_id"] != candidate["set_id"]:
        raise InvalidInputError("both runs must belong to the same evaluation set")
    for run in (base, candidate):
        if run["status"] in _ACTIVE:
            raise InvalidInputError(f"run {run['id']} has not finished")
    available = available_metrics(base_results) & available_metrics(candidate_results)
    listing = ", ".join(sorted(available)) or "none"
    if metric is None:
        metric = _default_metric(base, candidate, available)
    elif not is_question_metric(metric):
        raise InvalidInputError(
            f"metric '{metric}' is not scored per question; use one of: {listing}"
        )
    elif metric not in available:
        raise InvalidInputError(
            f"metric '{metric}' is not available in both runs; available: {listing}"
        )

    before = {r["position"]: r for r in base_results}
    after = {r["position"]: r for r in candidate_results}
    groups: dict[str, list[dict[str, Any]]] = {
        "regressed": [],
        "improved": [],
        "unchanged": [],
        "errors": [],
    }
    unscored = 0
    skipped = 0
    for position, item in enumerate(items):
        b, c = before.get(position), after.get(position)
        if b is None or c is None:
            skipped += 1
            continue  # not reached by a cancelled or interrupted run
        entry: dict[str, Any] = {
            "position": position,
            "item_id": item["id"],
            "question": item["question"],
        }
        if "error" in b or "error" in c:
            groups["errors"].append(
                entry | {"base_error": b.get("error"), "candidate_error": c.get("error")}
            )
            continue
        base_value, candidate_value = question_value(b, metric), question_value(c, metric)
        if base_value is None or candidate_value is None:
            unscored += 1
            continue
        difference = round(candidate_value - base_value, 4) + 0.0  # -0.0 becomes 0.0
        entry |= {"base": base_value, "candidate": candidate_value, "difference": difference}
        if abs(difference) < UNCHANGED_BELOW:
            groups["unchanged"].append(entry)
        elif difference < 0:
            groups["regressed"].append(entry)
        else:
            groups["improved"].append(entry)
    groups["regressed"].sort(key=lambda e: (e["difference"], e["position"]))
    groups["improved"].sort(key=lambda e: (-e["difference"], e["position"]))

    base_values = _aggregate_values(base.get("aggregates"))
    candidate_values = _aggregate_values(candidate.get("aggregates"))
    metrics = [
        {
            "name": name,
            "base": base_values[name],
            "candidate": candidate_values[name],
            "difference": round(candidate_values[name] - base_values[name], 4) + 0.0,
            "higher_is_better": name not in LOWER_IS_BETTER,
        }
        for name in sorted(base_values.keys() & candidate_values.keys())
    ]
    return {
        "base": base["id"],
        "candidate": candidate["id"],
        "set_id": base["set_id"],
        "metric": metric,
        "metrics": metrics,
        "snapshot_changes": _changes(base.get("snapshot"), candidate.get("snapshot")),
        "parameter_changes": _changes(base.get("params"), candidate.get("params")),
        "questions": groups,
        "unscored": unscored,
        "skipped": skipped,
        "partial": {
            "base": bool((base.get("aggregates") or {}).get("partial", False)),
            "candidate": bool((candidate.get("aggregates") or {}).get("partial", False)),
        },
    }
