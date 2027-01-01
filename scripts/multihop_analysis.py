"""Break a multi-hop benchmark report down by question type, rounds and stop reasons.

    uv run python scripts/multihop_analysis.py benchmarks/reports/<run> --pair single-3b:multi-3b

Reads ``per_query.jsonl`` and the dataset, for ``metadata.type``. The dataset is looked for at the
path in the manifest (where the home directory is ``~``), which is a path on the machine that ran
the benchmark; for a report made elsewhere pass ``--dataset``. For each variant and question type
it prints complete@10, recall@10, complete@5 and the answer scores (a dash for those the report
lacks); for multi-step variants the share of questions that ran a follow-up round, the stop
reasons and the follow-up generation latency; for each ``--pair`` the change in ``--metric``
(default complete@10) with the interval and p-value ``glassrag benchmark compare`` computes, and
the questions the second variant gained or lost.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from glassrag.core.errors import InvalidInputError
from glassrag.evaluation.datasets import load_beir
from glassrag.evaluation.significance import compare_paired

METRICS = ("complete@10", "recall@10", "complete@5")
ANSWERS = ("contains_answer", "token_f1", "exact_match")


def _mean(values: list[float]) -> str:
    return f"{statistics.fmean(values):.3f}" if values else "-"


def _pair_row(kind: str, before: list[float], after: list[float]) -> str:
    result = compare_paired(before, after)
    points, low, high = (100 * x for x in (result.difference, result.ci_low, result.ci_high))
    gained = sum(b > a for a, b in zip(before, after, strict=True))
    lost = sum(b < a for a, b in zip(before, after, strict=True))
    return (
        f"| {kind} | {result.n} | {result.mean_a:.3f} | {result.mean_b:.3f} "
        f"| {points:+.2f} [{low:+.2f}, {high:+.2f}] | {result.p_value:.4f} | {gained} | {lost} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--pair", action="append", default=[], help="base:new variant names")
    parser.add_argument("--metric", default="complete@10", help="metric the pairs are compared on")
    parser.add_argument("--dataset", type=Path, help="dataset directory (default: manifest path)")
    args = parser.parse_args()

    manifest = json.loads((args.report / "manifest.json").read_text(encoding="utf-8"))
    dataset_path = args.dataset or Path(manifest["dataset"]["path"]).expanduser()
    try:
        dataset = load_beir(dataset_path, manifest["dataset"]["split"])
    except InvalidInputError as exc:
        parser.error(f"{exc}; pass the dataset directory with --dataset")
    kinds = {q.id: str(q.metadata.get("type", "all")) for q in dataset.queries}
    rows = [
        json.loads(line)
        for line in (args.report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    unknown = {row["query_id"] for row in rows} - kinds.keys()
    if unknown:
        parser.error(f"{len(unknown)} of the report's questions are not in {dataset_path}")
    by_variant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_variant[row["variant"]].append(row)

    print("| Variant | Type | Questions | " + " | ".join(METRICS + ANSWERS) + " |")
    print("|---|---|---:|" + "---:|" * (len(METRICS) + len(ANSWERS)))
    for variant, variant_rows in by_variant.items():
        for kind in ("all", *sorted({kinds[r["query_id"]] for r in variant_rows})):
            chosen = [r for r in variant_rows if kind == "all" or kinds[r["query_id"]] == kind]
            cells = [
                _mean([r["metrics"][m] for r in chosen if m in r.get("metrics", {})])
                for m in METRICS
            ]
            cells += [
                _mean([r["answer"][m] for r in chosen if r.get("answer", {}).get(m) is not None])
                for m in ANSWERS
            ]
            print(f"| {variant} | {kind} | {len(chosen)} | " + " | ".join(cells) + " |")

    print("\n| Variant | Follow-up ran | Stop reasons | Follow-up generation p50 ms |")
    print("|---|---:|---|---:|")
    for variant, variant_rows in by_variant.items():
        steps = [r["multi_step"] for r in variant_rows if "multi_step" in r]
        if not steps:
            continue
        ran = sum(1 for s in steps if len(s["queries"]) > 1)
        stops = Counter(s["stop_reason"] for s in steps)
        generation = [ms for s in steps for ms in s["generation_ms"] if ms is not None]
        p50 = f"{statistics.median(generation):.0f}" if generation else "-"
        print(f"| {variant} | {ran / len(steps):.3f} | {dict(stops)} | {p50} |")

    for pair in args.pair:
        base_name, new_name = pair.split(":")
        base = {r["query_id"]: r for r in by_variant[base_name]}
        new = {r["query_id"]: r for r in by_variant[new_name]}
        shared = [
            q
            for q in sorted(set(base) & set(new))
            if all(args.metric in r.get("metrics", {}) for r in (base[q], new[q]))
        ]
        if not shared:
            parser.error(f"no question has {args.metric} in both {base_name} and {new_name}")
        print(f"\n{base_name} -> {new_name}, {args.metric} ({len(shared)} questions)\n")
        print(
            f"| Type | Questions | {base_name} | {new_name} | Points [95% interval] | p "
            "| Gained | Lost |"
        )
        print("|---|---:|---:|---:|---|---:|---:|---:|")
        for kind in ("all", *sorted({kinds[q] for q in shared})):
            ids = [q for q in shared if kind == "all" or kinds[q] == kind]
            before, after = ([r[q]["metrics"][args.metric] for q in ids] for r in (base, new))
            print(_pair_row(kind, before, after))


if __name__ == "__main__":
    main()
