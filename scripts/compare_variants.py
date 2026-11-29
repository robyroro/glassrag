"""Paired bootstrap comparison of benchmark variants from a report's per_query.jsonl.

    uv run python scripts/compare_variants.py benchmarks/reports/<run> --baseline bm25

For every variant it prints the mean metric with a 95% bootstrap confidence interval, and the
paired difference against the baseline with its interval. Queries without relevance judgments
are skipped. Resampling is over queries with a fixed seed, so output is reproducible.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path


def bootstrap_ci(values: list[float], *, samples: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)  # noqa: S311 - statistics, not security
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(samples))
    return means[int(0.025 * samples)], means[int(0.975 * samples) - 1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--metric", default="ndcg@10")
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--samples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=13)
    args = parser.parse_args()

    scores: dict[str, dict[str, float]] = defaultdict(dict)
    with (args.report / "per_query.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if "metrics" in row:
                scores[row["variant"]][row["query_id"]] = row["metrics"][args.metric]
    if args.baseline not in scores:
        raise SystemExit(f"unknown baseline {args.baseline!r}; variants: {', '.join(scores)}")

    base = scores[args.baseline]
    print(f"metric: {args.metric}, baseline: {args.baseline}, bootstrap samples: {args.samples}\n")
    print(f"{'variant':<24} {'n':>4} {'mean':>7} {'95% CI':>17} {'diff':>8} {'95% CI of diff':>19}")
    for variant, values in scores.items():
        queries = sorted(set(values) & set(base))
        own = [values[q] for q in queries]
        low, high = bootstrap_ci(own, samples=args.samples, seed=args.seed)
        line = f"{variant:<24} {len(own):>4} {sum(own) / len(own):>7.3f} [{low:6.3f}, {high:6.3f}]"
        if variant != args.baseline:
            diffs = [values[q] - base[q] for q in queries]
            d_low, d_high = bootstrap_ci(diffs, samples=args.samples, seed=args.seed)
            line += f" {sum(diffs) / len(diffs):>+8.3f} [{d_low:+7.3f}, {d_high:+7.3f}]"
        print(line)


if __name__ == "__main__":
    main()
