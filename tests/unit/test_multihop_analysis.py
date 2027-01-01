"""The multi-hop analysis script reads question types from the dataset the caller points at."""

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parents[2] / "scripts" / "multihop_analysis.py"
_spec = importlib.util.spec_from_file_location("multihop_analysis", _SCRIPT)
assert _spec is not None and _spec.loader is not None
multihop_analysis = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(multihop_analysis)

TYPES = {"q1": "bridge", "q2": "comparison"}


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _dataset(root: Path, types: dict[str, str]) -> Path:
    (root / "qrels").mkdir(parents=True)
    _write_jsonl(root / "corpus.jsonl", [{"_id": "d1", "title": "T", "text": "x"}])
    queries = [{"_id": q, "text": q, "metadata": {"type": t}} for q, t in types.items()]
    _write_jsonl(root / "queries.jsonl", queries)
    judged = "".join(f"{q}\td1\t1\n" for q in types)
    (root / "qrels" / "dev.tsv").write_text("query\tdoc\tscore\n" + judged, encoding="utf-8")
    return root


def _report(root: Path, dataset: Path) -> Path:
    root.mkdir()
    manifest = {"dataset": {"path": str(dataset), "split": "dev"}}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    scores = {"single": {"q1": 0.0, "q2": 1.0}, "default": {"q1": 1.0, "q2": 1.0}}
    rows: list[dict[str, object]] = [
        {"variant": variant, "query_id": q, "metrics": {"complete@5": score}}
        for variant, by_query in scores.items()
        for q, score in by_query.items()
    ]
    _write_jsonl(root / "per_query.jsonl", rows)
    return root


def _run(monkeypatch: pytest.MonkeyPatch, *args: object) -> None:
    argv = ["multihop_analysis.py", *map(str, args)]
    monkeypatch.setattr("sys.argv", [*argv, "--metric", "complete@5", "--pair", "single:default"])
    multihop_analysis.main()


def test_dataset_option_replaces_the_path_in_the_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _report(tmp_path / "report", tmp_path / "on-another-machine")
    _run(monkeypatch, report, "--dataset", _dataset(tmp_path / "here", TYPES))
    out = capsys.readouterr().out
    assert "| bridge | 1 | 0.000 | 1.000 | +100.00 " in out
    assert "| comparison | 1 | 1.000 | 1.000 | +0.00 " in out


def test_manifest_path_is_used_without_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(monkeypatch, _report(tmp_path / "report", _dataset(tmp_path / "here", TYPES)))
    assert "| bridge | 1 | 0.000 | 1.000 | +100.00 " in capsys.readouterr().out


def test_missing_dataset_names_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        _run(monkeypatch, _report(tmp_path / "report", tmp_path / "on-another-machine"))
    assert "--dataset" in capsys.readouterr().err


def test_dataset_without_the_questions_of_the_report_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _report(tmp_path / "report", tmp_path / "on-another-machine")
    other = _dataset(tmp_path / "other", {"q1": "bridge"})
    with pytest.raises(SystemExit):
        _run(monkeypatch, report, "--dataset", other)
    assert "1 of the report's questions" in capsys.readouterr().err
