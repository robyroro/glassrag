from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import SMOKE_DATASET, FakeGenerator
from rag_engine.core.errors import ConfigurationError
from rag_engine.evaluation.datasets import load_beir
from rag_engine.evaluation.runner import (
    BenchmarkConfig,
    BenchmarkRunner,
    Variant,
    load_benchmark_config,
)


def test_smoke_dataset_is_well_formed() -> None:
    dataset = load_beir(SMOKE_DATASET)
    ids = {d.id for d in dataset.corpus}
    assert len(dataset.corpus) == 17 and len(dataset.queries) == 30
    for qid, judgments in dataset.qrels.items():
        assert set(judgments) <= ids, qid
    unanswerable = [q for q in dataset.queries if not q.answerable]
    assert len(unanswerable) == 3 and all(q.id not in dataset.qrels for q in unanswerable)
    sample = dataset.sample(5, seed=1)
    assert len(sample.queries) == 5 and sample.queries == dataset.sample(5, seed=1).queries


def test_runner_writes_reproducible_reports(tmp_path: Path) -> None:
    config = BenchmarkConfig(
        name="unit",
        dataset=SMOKE_DATASET,
        k_values=(1, 5),
        base={"embedding": {"provider": "hashing", "dimension": 128}},
        variants=(
            Variant("sparse", {"retrieval": {"mode": "sparse"}}),
            Variant("hybrid", {"retrieval": {"mode": "hybrid"}}),
            Variant(
                "structure",
                {"chunking": {"strategy": "structure"}, "retrieval": {"mode": "sparse"}},
            ),
        ),
    )
    report = BenchmarkRunner(config, output_root=tmp_path).run()
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    rows = (report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    assert manifest["dataset"]["fingerprint_sha256"] == load_beir(SMOKE_DATASET).fingerprint
    assert manifest["software"]["rag-engine"]
    assert set(results) == {"sparse", "hybrid", "structure"}
    # sparse and hybrid share one index; the structure variant needs its own.
    assert (
        results["sparse"]["index_group"]
        == results["hybrid"]["index_group"]
        != results["structure"]["index_group"]
    )
    for result in results.values():
        assert result["judged_queries"] == 27
        assert all(0.0 <= v <= 1.0 for v in result["retrieval"].values())
        assert (
            result["latency"]["retrieval_total"]["p95_ms"]
            >= result["latency"]["retrieval_total"]["p50_ms"]
        )
    assert len(rows) == 90
    assert "| hybrid |" in (report / "summary.md").read_text(encoding="utf-8")


def test_runner_scores_generated_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("rag_engine.evaluation.runner.build_generator", lambda _s: FakeGenerator())
    config = BenchmarkConfig(
        name="generation",
        dataset=SMOKE_DATASET,
        k_values=(1, 5),
        base={"embedding": {"provider": "hashing", "dimension": 128}},
        variants=(Variant("answers", {"retrieval": {"mode": "sparse"}}),),
        generation_variants=("answers",),
        pricing={"fake-model": {"input_per_million": 1.0, "output_per_million": 2.0}},
    )
    report = BenchmarkRunner(config, output_root=tmp_path).run()
    result = json.loads((report / "results.json").read_text(encoding="utf-8"))["answers"]
    rows = [
        json.loads(line)
        for line in (report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    generation = result["generation"]
    assert generation["answers"] == 30 and generation["unanswerable"] == 3
    assert generation["answerable"] == 27
    assert "generation" in result["latency"]
    assert len(rows) == 30 and all("answerable" in r["answer"] for r in rows)
    assert all("prompt_tokens" in r["answer"] for r in rows)
    assert generation["prompt_tokens"] == sum(r["answer"]["prompt_tokens"] for r in rows) > 0
    assert generation["estimated_cost_usd"] > 0
    assert generation["pricing_used"] == {"input_per_million": 1.0, "output_per_million": 2.0}


def test_config_validation(tmp_path: Path) -> None:
    path = tmp_path / "b.toml"
    path.write_text('dataset = "x"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="variants"):
        load_benchmark_config(path)
    path.write_text(
        'dataset = "x"\n[[variants]]\nname = "a"\n[[variants]]\nname = "a"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="unique"):
        load_benchmark_config(path)


def test_manifest_paths_are_portable(tmp_path: Path) -> None:
    from rag_engine.evaluation.runner import portable_paths

    inside = str(Path.cwd() / "benchmarks" / "x.toml")
    outside = str(Path.home() / "private" / "file")
    rewritten = portable_paths({"a": inside, "b": [outside], "c": 3})
    assert rewritten["a"] == "./benchmarks/x.toml"
    assert rewritten["b"][0].startswith(("~/", "<tmp>/", "./"))
    assert rewritten["c"] == 3
