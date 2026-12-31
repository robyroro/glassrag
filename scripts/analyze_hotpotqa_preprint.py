"""Recompute the glassrag preprint tables from saved HotpotQA rankings and judgments."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from hotpotqa_fresh_split import used_ids

from glassrag.evaluation.datasets import load_beir
from glassrag.evaluation.metrics import complete_at_k, retrieval_metrics
from glassrag.evaluation.significance import compare_paired

METRICS = ("complete@5", "ndcg@5", "recall@5", "mrr@5", "hit_rate@2", "complete@2")


def summarize(pairs: Sequence[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    comparisons = {}
    for metric in METRICS:
        before = [base["metrics"][metric] for base, _ in pairs]
        after = [graph["metrics"][metric] for _, graph in pairs]
        comparisons[metric] = compare_paired(before, after).as_dict()
    transitions = Counter(
        (int(base["metrics"]["complete@5"]), int(graph["metrics"]["complete@5"]))
        for base, graph in pairs
    )
    return {
        "metrics": comparisons,
        "incomplete_both": transitions[0, 0],
        "gained": transitions[0, 1],
        "lost": transitions[1, 0],
        "complete_both": transitions[1, 1],
    }


def analyze(dataset: Path, report: Path) -> dict[str, Any]:
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    dev = load_beir(dataset, "dev")
    fresh = load_beir(dataset, "fresh")
    fresh_ids = {query.id for query in fresh.queries}
    if fresh_ids != {query.id for query in dev.queries} - used_ids(dev):
        raise ValueError("the fresh split differs from the intended development holdout")
    if fresh.fingerprint != manifest["dataset"]["fingerprint_sha256"]:
        raise ValueError("dataset fingerprint differs from the run manifest")
    sample = fresh.sample(manifest["dataset"]["max_queries"], manifest["dataset"]["seed"])
    queries = {query.id: query for query in sample.queries}

    runs: dict[str, dict[str, dict[str, Any]]] = {"single": {}, "default": {}}
    with (report / "per_query.jsonl").open(encoding="utf-8") as records:
        for line in records:
            row = json.loads(line)
            query_id = row["query_id"]
            variant = runs[row["variant"]]
            ranked = row["ranked_documents"]
            qrels = fresh.qrels[query_id]
            expected = retrieval_metrics(ranked, qrels, (2, 5))
            expected.update({f"complete@{k}": complete_at_k(ranked, qrels, k) for k in (2, 5)})
            if query_id in variant:
                raise ValueError(f"duplicate ranking for {query_id}")
            if any(not math.isclose(value, row["metrics"][key]) for key, value in expected.items()):
                raise ValueError(f"saved metrics disagree with the ranking for {query_id}")
            variant[query_id] = row
    if any(rows.keys() != queries.keys() for rows in runs.values()):
        raise ValueError("saved rankings do not match the sampled question IDs")

    pairs = [(runs["single"][query_id], runs["default"][query_id]) for query_id in queries]
    query_types = ("bridge", "comparison")
    groups = {
        kind: summarize(
            [pair for pair in pairs if queries[pair[0]["query_id"]].metadata["type"] == kind]
        )
        for kind in query_types
    }
    ranking_changes: Counter[str] = Counter()
    examples: dict[str, list[dict[str, Any]]] = {"gained": [], "lost": []}
    for base, graph in pairs:
        before, after = base["ranked_documents"], graph["ranked_documents"]
        added = set(after) - set(before)
        if before[:4] != after[:4]:
            ranking_changes["top_four_order_changed"] += 1
        if before != after:
            ranking_changes["order_changed"] += 1
        if added or set(before) - set(after):
            ranking_changes["membership_changed"] += 1
            judgment = fresh.qrels[base["query_id"]]
            if any(judgment.get(doc, 0) > 0 for doc in added):
                ranking_changes["added_judged_document"] += 1
        delta = graph["metrics"]["complete@5"] - base["metrics"]["complete@5"]
        if delta:
            query_id = base["query_id"]
            examples["gained" if delta > 0 else "lost"].append(
                {
                    "query_id": query_id,
                    "before": before,
                    "after": after,
                    "judgments": sorted(fresh.qrels[query_id]),
                }
            )

    return {
        "split_counts": {
            "dev": len(dev.queries),
            "fresh": len(fresh.queries),
            "sample": len(sample.queries),
        },
        "judged_documents_per_query": dict(
            Counter(len(fresh.qrels[query_id]) for query_id in queries)
        ),
        "groups": {"overall": summarize(pairs), **groups},
        "ranking_changes": dict(ranking_changes),
        "latency": {
            "retrieval_single_ms": np.percentile(
                [base["retrieval_latency_ms"] for base, _ in pairs], [50, 95]
            ).tolist(),
            "retrieval_graph_ms": np.percentile(
                [graph["retrieval_latency_ms"] for _, graph in pairs], [50, 95]
            ).tolist(),
            "graph_stage_ms": np.percentile(
                [graph["stage_latency_ms"]["graph"] for _, graph in pairs], [50, 95]
            ).tolist(),
            "first_single_ms": pairs[0][0]["retrieval_latency_ms"],
            "first_graph_ms": pairs[0][1]["retrieval_latency_ms"],
            "first_graph_build_ms": pairs[0][1]["graph"]["build_ms"],
        },
        "examples": examples,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.dataset, args.report), indent=2))


if __name__ == "__main__":
    main()
