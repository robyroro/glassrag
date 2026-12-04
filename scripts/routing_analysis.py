"""Evaluate the query router of ``retrieval.mode = "auto"`` on a suite report, offline.

    uv run python scripts/routing_analysis.py benchmarks/reports/<suite dir> [--metric ndcg@10]

For every benchmark of the suite that ran the ``bm25``, ``dense`` and ``hybrid`` variants, each
query is scored by the variant of the mode the router picks for it, and compared with ``hybrid``
(the default) and with the per-query oracle. The datasets must be present (their query texts are
read from the paths in each report's manifest, relative to the current directory).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from rag_engine.config import RoutingSettings
from rag_engine.evaluation.datasets import load_beir
from rag_engine.evaluation.reports import load_report
from rag_engine.evaluation.routing_analysis import analyze_routing, render_routing
from rag_engine.retrieval.routing import QueryRouter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("suite", type=Path, help="suite report directory (holds suite.json)")
    parser.add_argument("--metric", default="ndcg@10")
    parser.add_argument("--json", type=Path, help="also write the results as JSON here")
    args = parser.parse_args()

    suite = json.loads((args.suite / "suite.json").read_text(encoding="utf-8"))
    defaults = RoutingSettings()
    router = QueryRouter(
        lookup_max_words=defaults.lookup_max_words, long_query_words=defaults.long_query_words
    )
    results = []
    for entry in suite["benchmarks"]:
        report = load_report(args.suite / entry["report"])
        if not {"bm25", "dense", "hybrid"} <= set(report.variants):
            continue
        dataset = report.manifest["dataset"]
        loaded = load_beir(Path(dataset["path"]), dataset["split"])
        queries = {q.id: q.text for q in loaded.queries}
        results.append(analyze_routing(report, queries, router, metric=args.metric))
    print(render_routing(results, metric=args.metric, baseline="hybrid"))
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
