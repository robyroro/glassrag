"""Evaluate a query router offline from a benchmark report.

A router that decides from the query text alone picks, per query, one of the modes a report
already ran on the same index (``bm25``/``sparse``, ``dense``, ``hybrid``). Its score on a query is
therefore exactly the score of the chosen mode's variant on that query, so routing can be
evaluated without re-running retrieval. The oracle, which always picks the best mode for each
query, bounds what any such router could gain.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from rag_engine.core.errors import InvalidInputError
from rag_engine.core.models import RetrievalMode
from rag_engine.evaluation.reports import Report, format_p
from rag_engine.evaluation.significance import compare_paired, holm
from rag_engine.retrieval.routing import QueryRouter

DEFAULT_VARIANTS: dict[RetrievalMode, str] = {
    RetrievalMode.SPARSE: "bm25",
    RetrievalMode.DENSE: "dense",
    RetrievalMode.HYBRID: "hybrid",
}


def analyze_routing(
    report: Report,
    queries: Mapping[str, str],
    router: QueryRouter,
    *,
    metric: str = "ndcg@10",
    variants: Mapping[RetrievalMode, str] = DEFAULT_VARIANTS,
    baseline: RetrievalMode = RetrievalMode.HYBRID,
    seed: int = 13,
) -> dict[str, Any]:
    scores = {mode: report.scores(name, metric) for mode, name in variants.items()}
    common = sorted(set.intersection(*(set(s) for s in scores.values())) & set(queries))
    if not common:
        raise InvalidInputError(f"{report.name}: no query has scores for every mode")
    decisions = {q: router.route(queries[q]).mode for q in common}
    base = [scores[baseline][q] for q in common]
    routed = [scores[decisions[q]][q] for q in common]
    oracle = [max(scores[m][q] for m in variants) for q in common]
    return {
        "benchmark": report.name,
        "queries": len(common),
        "routes": {m.value: n for m, n in sorted(Counter(decisions.values()).items())},
        "means": {
            **{m.value: sum(scores[m][q] for q in common) / len(common) for m in variants},
            "auto": sum(routed) / len(common),
            "oracle": sum(oracle) / len(common),
        },
        "auto_vs_baseline": compare_paired(base, routed, seed=seed).as_dict(),
        "oracle_vs_baseline": compare_paired(base, oracle, seed=seed).as_dict(),
    }


def render_routing(results: list[dict[str, Any]], *, metric: str, baseline: str) -> str:
    adjusted = holm([r["auto_vs_baseline"]["p_value"] for r in results])
    lines = [
        f"# Query routing, evaluated offline ({metric})",
        "",
        "| Benchmark | Queries | Routed sparse / dense / hybrid | bm25 | dense | hybrid | auto "
        f"| auto - {baseline} [95% interval] | p (Holm) | oracle |",
        "|---|---:|---|---:|---:|---:|---:|---|---:|---:|",
    ]
    for r, p in zip(results, adjusted, strict=True):
        means, routes, c = r["means"], r["routes"], r["auto_vs_baseline"]
        lines.append(
            f"| {r['benchmark']} | {r['queries']} "
            f"| {routes.get('sparse', 0)} / {routes.get('dense', 0)} / {routes.get('hybrid', 0)} "
            f"| {means['sparse']:.3f} | {means['dense']:.3f} | {means['hybrid']:.3f} "
            f"| {means['auto']:.3f} | {c['difference']:+.4f} [{c['ci_low']:+.4f}, "
            f"{c['ci_high']:+.4f}] | {format_p(p)} | {means['oracle']:.3f} |"
        )
    lines += [
        "",
        "auto: each query scored by the mode the router picks for it (exact, since the modes ran "
        "on the same index). oracle: the best mode for each query, an upper bound for any "
        "per-query mode choice. Interval: paired bootstrap; p: paired randomization test, "
        "Holm-adjusted over the benchmarks.",
        "",
    ]
    return "\n".join(lines)
