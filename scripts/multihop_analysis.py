"""Break a multi-hop benchmark report down by question type, rounds and stop reasons.

    uv run python scripts/multihop_analysis.py benchmarks/reports/<run> --pair single-3b:multi-3b

Reads ``per_query.jsonl`` and the dataset named in the manifest, for ``metadata.type`` (the
manifest abbreviates the home directory as ``~``). For each variant and question type it prints
complete@10, recall@10 and the answer scores; for multi-step variants the share of questions that
ran a follow-up round, the stop reasons and the follow-up generation latency; for each ``--pair``
the questions where the second variant gained or lost a complete retrieval. Paired significance
tests come from ``rag-engine benchmark compare``.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from rag_engine.evaluation.datasets import load_beir

METRICS = ("complete@10", "recall@10", "complete@5")
ANSWERS = ("contains_answer", "token_f1", "exact_match")


def _mean(values: list[float]) -> str:
    return f"{statistics.fmean(values):.3f}" if values else "-"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--pair", action="append", default=[], help="base:new variant names")
    args = parser.parse_args()

    manifest = json.loads((args.report / "manifest.json").read_text(encoding="utf-8"))
    dataset_path = Path(manifest["dataset"]["path"]).expanduser()
    dataset = load_beir(dataset_path, manifest["dataset"]["split"])
    kinds = {q.id: str(q.metadata.get("type", "all")) for q in dataset.queries}
    rows = [
        json.loads(line)
        for line in (args.report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    by_variant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_variant[row["variant"]].append(row)

    print("| Variant | Type | Questions | " + " | ".join(METRICS + ANSWERS) + " |")
    print("|---|---|---:|" + "---:|" * (len(METRICS) + len(ANSWERS)))
    for variant, variant_rows in by_variant.items():
        for kind in ("all", *sorted({kinds[r["query_id"]] for r in variant_rows})):
            chosen = [r for r in variant_rows if kind == "all" or kinds[r["query_id"]] == kind]
            cells = [_mean([r["metrics"][m] for r in chosen if "metrics" in r]) for m in METRICS]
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
        shared = sorted(set(base) & set(new))
        print(f"\n{base_name} -> {new_name} ({len(shared)} questions)")
        for kind in ("all", *sorted({kinds[q] for q in shared})):
            ids = [q for q in shared if kind == "all" or kinds[q] == kind]
            gained = sum(
                1
                for q in ids
                if new[q]["metrics"]["complete@10"] > base[q]["metrics"]["complete@10"]
            )
            lost = sum(
                1
                for q in ids
                if new[q]["metrics"]["complete@10"] < base[q]["metrics"]["complete@10"]
            )
            print(f"  {kind}: complete@10 gained {gained}, lost {lost}")


if __name__ == "__main__":
    main()
