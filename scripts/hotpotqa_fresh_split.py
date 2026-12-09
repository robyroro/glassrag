"""Write the HotpotQA dev questions no experiment has looked at as their own split, ``fresh``.

    uv run python scripts/hotpotqa_fresh_split.py benchmarks/datasets/hotpotqa

Graph expansion's defaults were decided on two HotpotQA dev samples: the evaluation sample
(500 questions, seed 13: ``graph/hotpotqa-*.toml`` and ``multihop/hotpotqa-*.toml``) and the
development sample (1,000 of the remaining questions, seed 7, used by the gate and protect_named
probes). This writes ``qrels/fresh.tsv`` with the judgments of every other dev question, so a
benchmark with ``split = "fresh"`` samples only from questions outside both.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from rag_engine.evaluation.datasets import EvalDataset, load_beir

EVALUATION = (500, 13)  # max_queries, seed of the evaluation configs
DEVELOPMENT = (1000, 7)  # sample size, seed of the development probes


def used_ids(dev: EvalDataset) -> set[str]:
    evaluation = {q.id for q in dev.sample(*EVALUATION).queries}
    rest = EvalDataset(
        name=dev.name,
        path=dev.path,
        split=dev.split,
        corpus=dev.corpus,
        queries=tuple(q for q in dev.queries if q.id not in evaluation),
        qrels=dev.qrels,
        fingerprint=dev.fingerprint,
    )
    return evaluation | {q.id for q in rest.sample(*DEVELOPMENT).queries}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    dev = load_beir(args.dataset, "dev")
    used = used_ids(dev)
    fresh = [q.id for q in dev.queries if q.id not in used]
    target = args.dataset / "qrels" / "fresh.tsv"
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["query-id", "corpus-id", "score"])
        for qid in fresh:
            for doc, score in sorted(dev.qrels[qid].items()):
                writer.writerow([qid, doc, score])
    print(f"{len(dev.queries)} dev questions, {len(used)} used, {len(fresh)} fresh -> {target}")


if __name__ == "__main__":
    main()
