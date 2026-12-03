from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import SMOKE_DATASET
from rag_engine.cli.main import app
from rag_engine.core.errors import ConfigurationError, InvalidInputError
from rag_engine.evaluation.catalog import CATALOG, MANIFEST_NAME
from rag_engine.evaluation.reports import compare_reports, load_report, render_comparison
from rag_engine.evaluation.suite import SuiteRunner, load_suite, preflight

BASE = """
k_values = [1, 5, 10]
seed = 3
[base.embedding]
provider = "hashing"
dimension = 64
[[variants]]
name = "bm25"
retrieval = {{ mode = "sparse" }}
[[variants]]
name = "dense"
retrieval = {{ mode = "dense" }}
"""


def _write_suite(tmp_path: Path, extra_variant: bool = True) -> Path:
    data = tmp_path / "data"
    shutil.copytree(SMOKE_DATASET, data / "smoke-a")
    shutil.copytree(SMOKE_DATASET, data / "smoke-b")
    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / "_base.toml").write_text(BASE.format(), encoding="utf-8")
    (configs / "a.toml").write_text(
        'extends = "_base.toml"\nname = "a"\ndataset = "../data/smoke-a"\n'
        + (
            '[[variants]]\nname = "bm25"\nretrieval = { mode = "sparse" }\n'
            '[[variants]]\nname = "dense"\nretrieval = { mode = "dense" }\n'
            '[[variants]]\nname = "hybrid"\nretrieval = { mode = "hybrid" }\n'
            if extra_variant
            else ""
        ),
        encoding="utf-8",
    )
    (configs / "b.toml").write_text(
        'extends = "_base.toml"\nname = "b"\ndataset = "../data/smoke-b"\n', encoding="utf-8"
    )
    suite = tmp_path / "suite.toml"
    suite.write_text(
        'name = "unit-suite"\ndescription = "Two copies of the smoke set."\nbaseline = "bm25"\n'
        'metric = "ndcg@10"\nbenchmarks = ["configs/a.toml", "configs/b.toml"]\n',
        encoding="utf-8",
    )
    return suite


def test_suite_runs_and_summarizes(tmp_path: Path) -> None:
    suite = load_suite(_write_suite(tmp_path))
    assert [b.name for b in suite.benchmarks] == ["a", "b"]
    messages: list[str] = []
    report = SuiteRunner(suite, output_root=tmp_path / "reports", log=messages.append).run()
    manifest = json.loads((report / "suite.json").read_text(encoding="utf-8"))
    summary = (report / "summary.md").read_text(encoding="utf-8")

    assert manifest["suite"] == "unit-suite" and manifest["baseline"] == "bm25"
    assert manifest["variants"] == ["bm25", "dense", "hybrid"]
    assert set(manifest["results"]) == {"a", "b"}
    assert manifest["results"]["a"]["bm25"] == manifest["results"]["b"]["bm25"]
    assert manifest["macro_average"]["hybrid"]["datasets"] == 1
    assert manifest["macro_average"]["bm25"]["datasets"] == 2
    comparisons = {(c["benchmark"], c["variant"]): c for c in manifest["comparisons"]}
    assert set(comparisons) == {("a", "dense"), ("a", "hybrid"), ("b", "dense")}
    for c in comparisons.values():
        assert c["n"] == 27 and 0 < c["p_value"] <= c["p_holm"] <= 1
        assert c["ci_low"] <= c["difference"] <= c["ci_high"]
    for entry in manifest["benchmarks"]:
        assert (report / entry["report"] / "manifest.json").is_file()
    assert manifest["datasets"]["a"]["models"]["bm25"] == "feature-hashing-64"
    assert "| a | 17 | 30 |" in summary and "*Macro average*" in summary
    assert "(1)" in summary  # hybrid ran on one benchmark only
    assert "## Against the baseline (`bm25`)" in summary
    assert "not catalogued" in summary
    assert any("[2/2] benchmark b" in m for m in messages)


def test_suite_max_queries(tmp_path: Path) -> None:
    suite = load_suite(_write_suite(tmp_path, extra_variant=False))
    report = SuiteRunner(suite, output_root=tmp_path / "r", max_queries=6).run()
    manifest = json.loads((report / "suite.json").read_text(encoding="utf-8"))
    assert manifest["max_queries"] == 6
    assert manifest["datasets"]["a"]["queries"] == 6
    assert "Queries sampled per dataset: 6" in (report / "summary.md").read_text(encoding="utf-8")


def test_suite_validation(tmp_path: Path) -> None:
    path = _write_suite(tmp_path)
    original = path.read_text(encoding="utf-8")
    path.write_text(original.replace('baseline = "bm25"', 'baseline = "nope"'), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="no baseline variant 'nope'"):
        load_suite(path)
    path.write_text(original.replace("ndcg@10", "ndcg@20"), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="does not compute ndcg@20"):
        load_suite(path)
    path.write_text(original.replace("ndcg@10", "bleu@1"), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="unsupported suite metric"):
        load_suite(path)
    path.write_text(original.replace("configs/b.toml", "configs/a.toml"), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="unique"):
        load_suite(path)
    path.write_text('name = "x"\nbaseline = "bm25"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="no benchmarks"):
        load_suite(path)


def test_preflight_reports_missing_and_modified_datasets(tmp_path: Path) -> None:
    path = _write_suite(tmp_path, extra_variant=False)
    # Pretend dataset b is the catalogued nfcorpus: its files do not match the catalog.
    (tmp_path / "data" / "smoke-b" / MANIFEST_NAME).write_text(
        '{"name": "nfcorpus"}', encoding="utf-8"
    )
    shutil.rmtree(tmp_path / "data" / "smoke-a")
    suite = load_suite(path)
    problems = preflight(suite)
    assert len(problems) == 2
    assert problems[0].startswith("a: dataset file missing")
    assert "differs from the catalog entry nfcorpus" in problems[1]
    assert len(preflight(suite, allow_modified=True)) == 1
    with pytest.raises(ConfigurationError, match="cannot run"):
        SuiteRunner(suite, output_root=tmp_path / "r").run()
    assert not (tmp_path / "r").exists()  # nothing was started

    # A catalogued dataset that is missing points at the fetch command.
    (tmp_path / "data" / "scifact").mkdir()
    cfg = suite.benchmarks[0]
    from dataclasses import replace

    missing = replace(suite, benchmarks=(replace(cfg, dataset=tmp_path / "data" / "scifact"),))
    assert "benchmark datasets fetch scifact" in preflight(missing)[0]
    assert CATALOG["arguana"].ignore_identical_ids


def test_compare_reports(tmp_path: Path) -> None:
    suite = load_suite(_write_suite(tmp_path))
    report = SuiteRunner(suite, output_root=tmp_path / "reports").run()
    a, b = sorted(p for p in report.iterdir() if p.is_dir())
    same = compare_reports(load_report(a), load_report(b))
    assert [r["base_variant"] for r in same["comparisons"]] == ["bm25", "dense"]
    assert all(r["identical"] and r["difference"] == 0 for r in same["comparisons"])
    assert same["warnings"] == []

    pair = compare_reports(
        load_report(a), load_report(a), base_variant="bm25", new_variant="hybrid", metric="mrr@10"
    )
    row = pair["comparisons"][0]
    assert row["n"] == 27 and row["identical"] is False
    text = render_comparison(pair)
    assert "| bm25 | hybrid | 27 |" in text and "mrr@10" in text

    with pytest.raises(InvalidInputError, match="both"):
        compare_reports(load_report(a), load_report(b), base_variant="bm25")
    with pytest.raises(InvalidInputError, match="no per-query metric"):
        compare_reports(load_report(a), load_report(b), metric="ndcg@3")
    with pytest.raises(InvalidInputError, match="not a readable"):
        load_report(tmp_path)


def test_cli_suite_compare_and_datasets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    suite = _write_suite(tmp_path, extra_variant=False)
    result = runner.invoke(
        app, ["benchmark", "suite", "run", str(suite), "--output", "out", "--max-queries", "5"]
    )
    assert result.exit_code == 0, result.output
    assert "# Benchmark suite: unit-suite" in result.stdout
    suite_dir = next((tmp_path / "out").iterdir())
    a, b = sorted(p for p in suite_dir.iterdir() if p.is_dir())

    result = runner.invoke(app, ["benchmark", "compare", str(a), str(b), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["comparisons"][0]["identical"] is True

    result = runner.invoke(app, ["benchmark", "datasets", "list", "--root", "nowhere"])
    assert result.exit_code == 0, result.output
    assert "miracl-sw" in result.stdout and "missing" in result.stdout
    listed = runner.invoke(app, ["benchmark", "datasets", "list", "--root", "x", "--json"])
    assert {r["name"] for r in json.loads(listed.stdout)} == set(CATALOG)

    result = runner.invoke(app, ["benchmark", "datasets", "fetch", "nope"])
    assert result.exit_code == 1 and "unknown dataset" in result.output
    result = runner.invoke(app, ["benchmark", "datasets", "verify", "scifact", "--root", "x"])
    assert result.exit_code == 1 and "missing" in result.output


def test_routing_analysis(tmp_path: Path) -> None:
    from rag_engine.core.models import RetrievalMode
    from rag_engine.evaluation.datasets import load_beir
    from rag_engine.evaluation.routing_analysis import analyze_routing, render_routing
    from rag_engine.retrieval.routing import QueryRouter

    suite = load_suite(_write_suite(tmp_path))
    report_dir = SuiteRunner(suite, output_root=tmp_path / "reports").run()
    a = load_report(sorted(p for p in report_dir.iterdir() if p.is_dir())[0])
    queries = {q.id: q.text for q in load_beir(SMOKE_DATASET).queries}
    variants = {
        RetrievalMode.SPARSE: "bm25",
        RetrievalMode.DENSE: "dense",
        RetrievalMode.HYBRID: "hybrid",
    }
    # Route every query to dense: auto must equal the dense variant exactly.
    result = analyze_routing(
        a, queries, QueryRouter(lookup_max_words=0, long_query_words=1), variants=variants
    )
    assert result["routes"] == {"dense": 27}
    assert result["means"]["auto"] == pytest.approx(result["means"]["dense"])
    assert result["means"]["oracle"] >= max(result["means"][m] for m in ("sparse", "dense",
                                                                          "hybrid"))  # fmt: skip
    default = analyze_routing(a, queries, QueryRouter(), variants=variants)
    assert sum(default["routes"].values()) == 27
    text = render_routing([result, default], metric="ndcg@10", baseline="hybrid")
    assert "| a | 27 | 0 / 27 / 0 |" in text
    with pytest.raises(InvalidInputError, match="no query"):
        analyze_routing(a, {}, QueryRouter(), variants=variants)
