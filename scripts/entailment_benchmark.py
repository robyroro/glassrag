"""Evaluate citation checks (lexical support, NLI entailment) on SciFact claims.

    uv run python scripts/entailment_benchmark.py [--output benchmarks/reports] [--limit N]

Downloads the SciFact release (pinned SHA-256) into ``benchmarks/datasets/.downloads`` and the
NLI models (pinned revisions) into the model cache, scores every (claim, cited abstract) pair of
the train and dev splits with each checker, and writes a report directory with ``manifest.json``,
``results.json``, ``per_pair.jsonl`` and ``summary.md``.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from rag_engine.evaluation.entailment_eval import (
    SCIFACT_CLAIMS,
    Checker,
    evaluate,
    label_counts,
    lexical_checker,
    load_pairs,
    nli_checker,
    render,
)
from rag_engine.evaluation.fetch import download
from rag_engine.evaluation.runner import _hardware, _versions, git_state, portable_paths
from rag_engine.grounding.entailment import OnnxEntailment

# (checker name, model, revision, premise mode, premise text)
NLI_CHECKERS = [
    (
        "xsmall-passage",
        "cross-encoder/nli-deberta-v3-xsmall",
        "a150876415327c80daeff35ca6f68f5ed8cf5c24",
        "passage",
        "abstract",
    ),
    (
        "xsmall-sentences",
        "cross-encoder/nli-deberta-v3-xsmall",
        "a150876415327c80daeff35ca6f68f5ed8cf5c24",
        "sentences",
        "abstract",
    ),
    (
        "minilm-sentences",
        "cross-encoder/nli-MiniLM2-L6-H768",
        "b95119ce93d3e065de6214e38cd4a97b0f2f2c6d",
        "sentences",
        "abstract",
    ),
    (
        "small-sentences",
        "cross-encoder/nli-deberta-v3-small",
        "fa2804872c3b4bd748f38c0185cc85775361e735",
        "sentences",
        "abstract",
    ),
    (
        "base-sentences",
        "cross-encoder/nli-deberta-v3-base",
        "6c749ce3425cd33b46d187e45b92bbf96ee12ec7",
        "sentences",
        "abstract",
    ),
    (
        "xsmall-rationale",
        "cross-encoder/nli-deberta-v3-xsmall",
        "a150876415327c80daeff35ca6f68f5ed8cf5c24",
        "passage",
        "rationale",
    ),
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, default=Path("benchmarks/reports"))
    parser.add_argument("--downloads", type=Path, default=Path("benchmarks/datasets/.downloads"))
    parser.add_argument("--cache", type=Path, default=Path(".rag-engine/models"))
    parser.add_argument("--only", nargs="*", help="checker names to run (default: all)")
    parser.add_argument("--limit", type=int, default=0, help="sample this many pairs (testing)")
    args = parser.parse_args()

    started = datetime.now(UTC)
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        archive = download(SCIFACT_CLAIMS, args.downloads, client, print)
    pairs = load_pairs(archive)
    if args.limit:
        pairs = random.Random(13).sample(pairs, min(args.limit, len(pairs)))  # noqa: S311
    print(f"{len(pairs)} pairs: {label_counts(pairs)}")

    checkers: list[Checker] = [lexical_checker()]
    models: dict[str, dict[str, object]] = {}
    scorers: dict[str, OnnxEntailment] = {}
    for name, model, revision, mode, premise in NLI_CHECKERS:
        if args.only and name not in args.only:
            continue
        scorer = OnnxEntailment(model, revision=revision, cache_dir=args.cache, premise=mode)
        scorers[name] = scorer
        text = "the rationale sentences" if premise == "rationale" else "the abstract"
        how = "windows of 2 sentences, best one" if mode == "sentences" else "one premise"
        checkers.append(nli_checker(name, scorer, premise, f"{model}: {text}, {how}"))
        models[name] = {"model": model, "revision": revision, "premise_mode": mode,
                        "premise_text": premise, "onnx_file": "onnx/model.onnx",
                        "window_sentences": 2, "max_length": 512}  # fmt: skip
    timings: dict[str, float] = {}

    def timed(checker: Checker) -> Checker:
        def score(batch):  # type: ignore[no-untyped-def]
            start = time.perf_counter()
            result = checker.score(batch)
            timings[checker.name] = round(time.perf_counter() - start, 1)
            return result

        return Checker(checker.name, checker.premise, score, checker.description)

    results, rows = evaluate(pairs, [timed(c) for c in checkers], log=print)
    for name, seconds in timings.items():
        results[name]["seconds"] = seconds
    for name, scorer in scorers.items():
        models[name]["resolved_revision"] = scorer.resolved_revision
    finished = datetime.now(UTC)

    manifest = {
        "benchmark": "entailment-scifact",
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "hardware": _hardware(),
        "software": _versions(),
        "git": git_state(Path(__file__).parent),
        "data": {
            "url": SCIFACT_CLAIMS.url,
            "sha256": SCIFACT_CLAIMS.sha256,
            "license": "CC BY-NC 2.0",
            "limit": args.limit,
        },
        "pairs": {s: sum(1 for p in pairs if p.split == s) for s in ("train", "dev")},
        "labels": label_counts(pairs),
        "models": models,
    }
    report = args.output / f"{started.strftime('%Y%m%dT%H%M%SZ')}_entailment-scifact"
    report.mkdir(parents=True, exist_ok=False)
    manifest = portable_paths(manifest)
    (report / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (report / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    with (report / "per_pair.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    (report / "summary.md").write_text(render(manifest, results), encoding="utf-8")
    print(f"report: {report}")


if __name__ == "__main__":
    main()
