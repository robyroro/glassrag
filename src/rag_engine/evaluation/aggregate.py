"""Aggregate a run's per-question results.

Aggregates are always computed from stored results, so a run interrupted by a restart gets the
same summary as one that ended normally.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.evaluation.answers import summarize_answers
from rag_engine.evaluation.metrics import latency_summary


def aggregate_results(
    results: Sequence[Mapping[str, Any]], *, answers: bool, partial: bool
) -> dict[str, Any]:
    """Means over questions that did not fail; latency summaries; answer metrics if scored."""
    ok = [r for r in results if "error" not in r]
    judged = [r for r in ok if r.get("metrics")]
    names = sorted({name for r in judged for name in r["metrics"]})
    latencies: dict[str, list[float]] = defaultdict(list)
    for r in ok:
        latencies["retrieval_total"].append(r["retrieval_latency_ms"])
        for stage, value in r["stage_latency_ms"].items():
            latencies[stage].append(value)
    aggregates: dict[str, Any] = {
        "questions": len(results),
        "judged": len(judged),
        "errors": len(results) - len(ok),
        "partial": partial,
        "retrieval": {
            name: round(sum(r["metrics"][name] for r in judged) / len(judged), 4) for name in names
        },
        "latency": {name: latency_summary(values) for name, values in sorted(latencies.items())},
    }
    if answers:
        records = [r["answer"] for r in ok if "answer" in r]
        summary = summarize_answers(records)
        summary["generation_latency"] = latency_summary(
            [r["generation_latency_ms"] for r in records if r["generation_latency_ms"] is not None]
        )
        aggregates["answers"] = summary
    return aggregates
