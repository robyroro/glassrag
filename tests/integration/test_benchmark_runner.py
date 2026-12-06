from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path

import pytest

from helpers import SMOKE_DATASET, FakeGenerator
from rag_engine import __version__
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


def test_runner_writes_reproducible_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed_version = metadata.version

    def version(name: str) -> str:
        return "0.0.0" if name == "rag-engine" else installed_version(name)

    monkeypatch.setattr(metadata, "version", version)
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
    assert manifest["software"]["rag-engine"] == __version__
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


def test_config_extends_a_parent(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "base").mkdir()
    (tmp_path / "base" / "_base.toml").write_text(
        """
k_values = [1, 10]
seed = 7
[base.embedding]
provider = "hashing"
dimension = 64
[base.retrieval]
candidate_k = 20
[[variants]]
name = "parent-only"
retrieval = { mode = "dense" }
""",
        encoding="utf-8",
    )
    child = tmp_path / "child.toml"
    child.write_text(
        """
extends = "base/_base.toml"
name = "child"
dataset = "data"
ignore_identical_ids = true
[base.retrieval]
mode = "sparse"
[[variants]]
name = "a"
[[variants]]
name = "b"
retrieval = { mode = "hybrid" }
""",
        encoding="utf-8",
    )
    cfg = load_benchmark_config(child)
    assert cfg.name == "child" and cfg.seed == 7 and cfg.k_values == (1, 10)
    assert cfg.dataset == (tmp_path / "data").resolve()
    assert cfg.base["retrieval"] == {"candidate_k": 20, "mode": "sparse"}
    assert cfg.base["embedding"]["dimension"] == 64
    assert [v.name for v in cfg.variants] == ["a", "b"]  # replaced, not merged
    assert cfg.ignore_identical_ids is True


def test_config_extends_cycle_and_missing_parent(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_text('extends = "b.toml"\n', encoding="utf-8")
    (tmp_path / "b.toml").write_text('extends = "a.toml"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="extends itself"):
        load_benchmark_config(tmp_path / "a.toml")
    (tmp_path / "c.toml").write_text('extends = "missing.toml"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="cannot read"):
        load_benchmark_config(tmp_path / "c.toml")


def _self_retrieval_dataset(root: Path) -> Path:
    """Queries that are also corpus documents (as in ArguAna)."""
    (root / "qrels").mkdir(parents=True)
    docs = {
        "q1": "solar panels cut household energy bills",
        "d1": "solar panels are expensive and rarely cut bills",
        "q2": "school uniforms improve discipline",
        "d2": "uniforms do not improve discipline in schools",
        "x": "unrelated text about cooking pasta",
    }
    (root / "corpus.jsonl").write_text(
        "".join(json.dumps({"_id": k, "title": "", "text": v}) + "\n" for k, v in docs.items()),
        encoding="utf-8",
    )
    (root / "queries.jsonl").write_text(
        "".join(json.dumps({"_id": q, "text": docs[q]}) + "\n" for q in ("q1", "q2")),
        encoding="utf-8",
    )
    (root / "qrels" / "test.tsv").write_text(
        "query-id\tcorpus-id\tscore\nq1\td1\t1\nq2\td2\t1\n", encoding="utf-8"
    )
    return root


def test_ignore_identical_ids(tmp_path: Path) -> None:
    dataset = _self_retrieval_dataset(tmp_path / "args")
    results = {}
    for ignore in (False, True):
        config = BenchmarkConfig(
            name=f"ignore-{ignore}",
            dataset=dataset,
            k_values=(1,),
            base={"embedding": {"provider": "hashing", "dimension": 64}},
            variants=(Variant("sparse", {"retrieval": {"mode": "sparse"}}),),
            ignore_identical_ids=ignore,
        )
        report = BenchmarkRunner(config, output_root=tmp_path / "reports").run()
        results[ignore] = json.loads((report / "results.json").read_text(encoding="utf-8"))
        rows = [
            json.loads(line)
            for line in (report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["dataset"]["ignore_identical_ids"] is ignore
        if ignore:
            assert all(r["query_id"] not in r["ranked_documents"] for r in rows)
    # Without the option each query finds itself first, which is not a judged hit.
    assert results[False]["sparse"]["retrieval"]["hit_rate@1"] == 0.0
    assert results[True]["sparse"]["retrieval"]["hit_rate@1"] == 1.0


def test_manifest_records_git_and_catalog(tmp_path: Path) -> None:
    from rag_engine.evaluation.catalog import MANIFEST_NAME

    dataset = _self_retrieval_dataset(tmp_path / "scifact")
    (dataset / MANIFEST_NAME).write_text('{"name": "scifact"}', encoding="utf-8")
    messages: list[str] = []
    config = BenchmarkConfig(
        name="catalog",
        dataset=dataset,
        k_values=(1,),
        base={"embedding": {"provider": "hashing", "dimension": 64}},
        variants=(Variant("sparse", {"retrieval": {"mode": "sparse"}}),),
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "reports", log=messages.append).run()
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dataset"]["catalog"]["name"] == "scifact"
    assert manifest["dataset"]["catalog"]["matches"] is False
    assert any("differs from the catalog" in m for m in messages)
    assert set(manifest["git"]) == {"commit", "dirty"}


def _long_documents(root: Path) -> Path:
    """Two Markdown documents with sections, and questions with evidence passages."""
    (root / "qrels").mkdir(parents=True)
    filler = " ".join(f"filler{i} words about nothing in particular." for i in range(40))
    docs = {
        "paper-a": "## Abstract\n\nA study of glaciers.\n\n## Method\n\n"
        f"{filler}\n\nWe measured ice thickness with ground radar at nine stations.\n\n"
        f"## Results\n\n{filler}\n\nThe glaciers lost twelve metres since 1990.\n",
        "paper-b": "## Abstract\n\nA study of bees.\n\n## Method\n\n"
        f"{filler}\n\nHives were weighed every morning on digital scales.\n\n"
        f"## Results\n\n{filler}\n\nColonies grew fastest in late spring.\n",
    }
    (root / "corpus.jsonl").write_text(
        "".join(
            json.dumps({"_id": k, "title": k, "text": v, "format": "md"}) + "\n"
            for k, v in docs.items()
        ),
        encoding="utf-8",
    )
    queries = [
        ("q1", "how was ice thickness measured", "paper-a",
         [["We measured ice thickness with ground radar at nine stations."]]),
        ("q2", "how much ice did the glaciers lose", "paper-a",
         [["The glaciers lost twelve metres since 1990."], ["not in the text at all"]]),
        ("q3", "how were the hives weighed", "paper-b",
         ["Hives were weighed every morning on digital scales."]),
    ]  # fmt: skip
    (root / "queries.jsonl").write_text(
        "".join(json.dumps({"_id": q, "text": t, "evidence": e}) + "\n" for q, t, _, e in queries),
        encoding="utf-8",
    )
    (root / "qrels" / "test.tsv").write_text(
        "query-id\tcorpus-id\tscore\n" + "".join(f"{q}\t{d}\t1\n" for q, _, d, _ in queries),
        encoding="utf-8",
    )
    return root


def test_evidence_metrics_and_document_scope(tmp_path: Path) -> None:
    dataset = _long_documents(tmp_path / "long")
    loaded = load_beir(dataset)
    assert loaded.corpus[0].format == "md"
    assert loaded.queries[2].evidence == (("Hives were weighed every morning on digital scales.",),)
    config = BenchmarkConfig(
        name="evidence",
        dataset=dataset,
        k_values=(1, 5),
        base={
            "embedding": {"provider": "hashing", "dimension": 64},
            "chunking": {"max_tokens": 48, "overlap_tokens": 0},
        },
        variants=(
            Variant("fixed", {"chunking": {"strategy": "fixed"}, "retrieval": {"mode": "sparse"}}),
            Variant(
                "structure",
                {"chunking": {"strategy": "structure"}, "retrieval": {"mode": "sparse"}},
            ),
        ),
        scopes=("corpus", "document"),
        evidence_budgets=(16, 64, 512),
    )
    messages: list[str] = []
    report = BenchmarkRunner(config, output_root=tmp_path / "r", log=messages.append).run()
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert set(results) == {"fixed@corpus", "fixed@document", "structure@corpus",
                            "structure@document"}  # fmt: skip
    assert manifest["evidence"] == {"queries": 3, "passages": 4, "unlocated_passages": 1}
    assert manifest["scopes"] == ["corpus", "document"]
    assert any("3 of 4 passages located" in m for m in messages)
    for name, result in results.items():
        r = result["retrieval"]
        assert result["evidence_queries"] == 3
        assert r["evidence_recall@16"] <= r["evidence_recall@64"] <= r["evidence_recall@512"]
        assert 0.0 <= r["evidence_hit@512"] <= 1.0
        assert result["scope"] == name.split("@")[1]
    # With the whole of both documents within budget, the evidence is always fully covered.
    assert results["structure@document"]["retrieval"]["evidence_recall@512"] == 1.0
    # Document scope only returns chunks of the judged document.
    document_rows = [r for r in rows if r["variant"].endswith("@document")]
    assert all(r["ranked_documents"] == list(loaded.qrels[r["query_id"]]) for r in document_rows)
    summary = (report / "summary.md").read_text(encoding="utf-8")
    assert "## Evidence within a token budget" in summary and "| fixed@document |" in summary


def test_scope_and_budget_validation(tmp_path: Path) -> None:
    path = tmp_path / "b.toml"
    base = 'dataset = "x"\n[[variants]]\nname = "a"\n'
    path.write_text('scopes = ["page"]\n' + base, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="scopes"):
        load_benchmark_config(path)
    path.write_text("evidence_budgets = [0]\n" + base, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="positive"):
        load_benchmark_config(path)
    path.write_text('scopes = ["document"]\nevidence_budgets = [512, 128]\n' + base, "utf-8")
    cfg = load_benchmark_config(path)
    assert cfg.evidence_budgets == (128, 512)
    assert cfg.result_name("a", "document") == "a@document"


def test_evidence_in_returned_hits_with_adaptive_depth(tmp_path: Path) -> None:
    dataset = _long_documents(tmp_path / "long")
    config = BenchmarkConfig(
        name="returned",
        dataset=dataset,
        k_values=(1,),
        base={
            "embedding": {"provider": "hashing", "dimension": 64},
            "chunking": {"max_tokens": 48, "overlap_tokens": 0},
            "retrieval": {"mode": "dense"},
        },
        variants=(
            Variant("top2", {"retrieval": {"top_k": 2}}),
            Variant("top8", {"retrieval": {"top_k": 8}}),
            Variant(
                "adaptive",
                {"retrieval": {"top_k": 8, "adaptive_depth": {"enabled": True, "ratio": 0.6}}},
            ),
        ),
        scopes=("document",),
        evidence_returned=True,
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "r").run()
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    top2, top8, adaptive = (results[f"{n}@document"]["retrieval"] for n in ("top2", "top8",
                                                                            "adaptive"))  # fmt: skip
    assert top2["returned_chunks"] <= 2 < top8["returned_chunks"]
    assert top2["returned_tokens"] < top8["returned_tokens"]
    assert top2["returned_evidence_recall"] <= top8["returned_evidence_recall"]
    assert 1 <= adaptive["returned_chunks"] <= top8["returned_chunks"]
    summary = (report / "summary.md").read_text(encoding="utf-8")
    assert "## Evidence in the returned hits" in summary and "| adaptive@document |" in summary


def test_evidence_returned_excludes_budgets(tmp_path: Path) -> None:
    path = tmp_path / "b.toml"
    path.write_text(
        'dataset = "x"\nevidence_returned = true\nevidence_budgets = [64]\n'
        '[[variants]]\nname = "a"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="choose one"):
        load_benchmark_config(path)


def test_context_evidence_with_cap_and_compression(tmp_path: Path) -> None:
    dataset = _long_documents(tmp_path / "long")
    config = BenchmarkConfig(
        name="context",
        dataset=dataset,
        k_values=(1,),
        base={
            "embedding": {"provider": "hashing", "dimension": 64},
            "chunking": {"max_tokens": 48, "overlap_tokens": 0},
            "retrieval": {"mode": "dense", "top_k": 10},
        },
        variants=(
            Variant("cap1", {"context": {"max_chunks_per_document": 1}}),
            Variant("nocap", {"context": {"max_chunks_per_document": 10}}),
            Variant(
                "compressed",
                {"context": {"max_chunks_per_document": 10, "compression": "extractive"}},
            ),
        ),
        scopes=("document", "corpus"),
        context_budgets=(64, 256),
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "r").run()
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    cap1, nocap, compressed = (
        results[f"{n}@document"]["retrieval"] for n in ("cap1", "nocap", "compressed")
    )
    # Inside one document the cap does not apply; across the two papers it keeps one chunk each.
    assert cap1 == nocap
    corpus_cap1, corpus_nocap = (results[f"{n}@corpus"]["retrieval"] for n in ("cap1", "nocap"))
    assert corpus_cap1["context_chunks@256"] <= 2 < corpus_nocap["context_chunks@256"]
    for r in (cap1, nocap, compressed):
        assert r["context_tokens@64"] <= 64 and r["context_tokens@256"] <= 256
        assert 0 <= r["context_evidence_recall@64"] <= r["context_evidence_recall@256"] + 1e-9
    assert compressed["context_chunks@64"] >= nocap["context_chunks@64"]
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["context_budgets"] == [64, 256] and manifest["evidence"]["queries"] > 0
    summary = (report / "summary.md").read_text(encoding="utf-8")
    assert "## Evidence in the assembled context" in summary
    assert "| compressed@document |" in summary


def test_context_budgets_validation(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    base = 'dataset = "x"\n[[variants]]\nname = "a"\n'
    path.write_text("context_budgets = [0]\n" + base, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="positive"):
        load_benchmark_config(path)
    path.write_text("context_budgets = [64]\nevidence_budgets = [64]\n" + base, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="choose one"):
        load_benchmark_config(path)
    path.write_text("context_budgets = [512, 128]\nevidence_returned = true\n" + base, "utf-8")
    cfg = load_benchmark_config(path)
    assert cfg.context_budgets == (128, 512) and cfg.needs_evidence


def test_aggregate_metrics_keep_six_decimals(tmp_path: Path) -> None:
    config = BenchmarkConfig(
        name="decimals",
        dataset=_self_retrieval_dataset(tmp_path / "args"),  # nDCG@10 = 1 / log2(3) per query
        k_values=(10,),
        base={"embedding": {"provider": "hashing", "dimension": 64}},
        variants=(Variant("sparse", {"retrieval": {"mode": "sparse"}}),),
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "reports").run()
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (report / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    for name, value in results["sparse"]["retrieval"].items():
        scores = [r["metrics"][name] for r in rows if r.get("metrics")]
        assert value == round(sum(scores) / len(scores), 6), name
    assert results["sparse"]["retrieval"]["ndcg@10"] == 0.63093


def test_queries_over_the_engine_limit_are_truncated(tmp_path: Path) -> None:
    dataset = _self_retrieval_dataset(tmp_path / "long")
    long_text = "solar panels cut household energy bills " * 200  # about 8,000 characters
    (dataset / "queries.jsonl").write_text(
        json.dumps({"_id": "q1", "text": long_text}) + "\n"
        + json.dumps({"_id": "q2", "text": "school uniforms improve discipline"}) + "\n",
        encoding="utf-8",
    )  # fmt: skip
    config = BenchmarkConfig(
        name="long",
        dataset=dataset,
        k_values=(1,),
        base={"embedding": {"provider": "hashing", "dimension": 64}},
        variants=(Variant("sparse", {"retrieval": {"mode": "sparse"}}),),
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "reports").run()
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dataset"]["truncated_queries"] == 1
    assert manifest["dataset"]["max_query_chars"] == 4000
    assert "(1 truncated to 4000 characters)" in (report / "summary.md").read_text("utf-8")
    loaded = load_beir(dataset, "test")
    cut, count = loaded.truncate_queries(4000)
    assert count == 1
    text = cut.queries[0].text
    assert len(text) <= 4000 and long_text.startswith(text) and long_text[len(text)] == " "
    assert cut.queries[1] == loaded.queries[1]


def test_unanswerable_queries_in_document_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rag_engine.evaluation.reports import load_report

    monkeypatch.setattr("rag_engine.evaluation.runner.build_generator", lambda _s: FakeGenerator())
    root = _long_documents(tmp_path / "long")
    with (root / "queries.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"_id": "q4", "text": "who funded the bee study",
                                 "answerable": False,
                                 "metadata": {"document": "paper-b"}}) + "\n")  # fmt: skip
        handle.write(
            json.dumps({"_id": "q5", "text": "no paper named", "answerable": False}) + "\n"
        )
    config = BenchmarkConfig(
        name="answers",
        dataset=root,
        k_values=(1,),
        base={"embedding": {"provider": "hashing", "dimension": 64}},
        variants=(Variant("answers", {"retrieval": {"mode": "sparse"}}),),
        generation_variants=("answers",),
        scopes=("document",),
    )
    report = BenchmarkRunner(config, output_root=tmp_path / "r").run()
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dataset"]["unanswerable_queries_evaluated"] == 2
    rows = {
        r["query_id"]: r
        for r in map(json.loads, (report / "per_query.jsonl").read_text("utf-8").splitlines())
    }
    # q4 is asked about the paper it names; q5 names none, so the document scope skips it.
    assert set(rows) == {"q1", "q2", "q3", "q4"}
    assert set(rows["q4"]["ranked_documents"]) <= {"paper-b"}
    assert rows["q4"]["answer"]["answerable"] is False and "metrics" not in rows["q4"]
    loaded = load_report(report)
    assert set(loaded.scores("answers@document", "false_abstention")) == {"q1", "q2", "q3"}
    assert set(loaded.scores("answers@document", "correct_abstention")) == {"q4"}
    assert set(loaded.scores("answers@document", "recall@1")) == {"q1", "q2", "q3"}
