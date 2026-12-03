from __future__ import annotations

import io
import json
import tarfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from rag_engine.core.errors import InvalidInputError
from rag_engine.evaluation.answers import summarize_answers
from rag_engine.evaluation.entailment_eval import (
    auroc,
    balanced_accuracy,
    best_threshold,
    bootstrap_auroc_difference,
    evaluate,
    label_counts,
    lexical_checker,
    load_pairs,
    nli_checker,
    render,
)
from rag_engine.grounding.entailment import EntailmentScore


def test_auroc_handles_ties_and_degenerate_labels() -> None:
    assert auroc([0.9, 0.8, 0.1, 0.2], [True, True, False, False]) == 1.0
    assert auroc([0.1, 0.2, 0.9, 0.8], [True, True, False, False]) == 0.0
    assert auroc([0.5, 0.5, 0.5, 0.5], [True, False, True, False]) == 0.5
    assert auroc([0.9, 0.5, 0.5, 0.1], [True, True, False, False]) == pytest.approx(0.875)
    assert auroc([0.1, 0.2], [True, True]) != auroc([0.1, 0.2], [True, True])  # nan


def test_threshold_and_balanced_accuracy() -> None:
    scores = [0.9, 0.7, 0.4, 0.3, 0.6]
    positives = [True, True, False, False, False]
    t = best_threshold(scores, positives)
    assert t == 0.7
    assert balanced_accuracy(scores, positives, t) == 1.0
    assert balanced_accuracy(scores, positives, 0.5) == pytest.approx((1 + 2 / 3) / 2)


def test_bootstrap_difference_is_paired_by_claim() -> None:
    positives = [True, False] * 20
    worse = [0.5] * 40
    better = [0.9 if p else 0.1 for p in positives]
    result = bootstrap_auroc_difference(
        worse, better, positives, clusters=[i // 2 for i in range(40)], resamples=200
    )
    assert result["difference"] == 0.5
    assert result["ci_low"] == result["ci_high"] == 0.5
    assert result["p_value"] == 0.0


def _archive(path: Path) -> Path:
    corpus = [
        {
            "doc_id": 1,
            "title": "Glaciers",
            "abstract": ["Glaciers retreat in warm summers.", "Ice is cold."],
        },
        {"doc_id": 2, "title": "Bees", "abstract": ["Bees pollinate flowers.", "Honey is sweet."]},
        {"doc_id": 3, "title": "Pasta", "abstract": ["Boil pasta in salted water."]},
    ]
    train = [
        {
            "id": 1,
            "claim": "Warm summers make glaciers retreat.",
            "evidence": {"1": [{"sentences": [0], "label": "SUPPORT"}]},
            "cited_doc_ids": [1],
        },
        {
            "id": 2,
            "claim": "Bees never visit flowers.",
            "evidence": {"2": [{"sentences": [0], "label": "CONTRADICT"}]},
            "cited_doc_ids": [2, 3],
        },
        {"id": 3, "claim": "Pasta grows on trees.", "evidence": {}, "cited_doc_ids": [3, 99]},
    ]
    dev = [
        {"id": 4, "claim": "Glaciers retreat when summers warm.",
         "evidence": {"1": [{"sentences": [0], "label": "SUPPORT"}]}, "cited_doc_ids": [1]},
        {"id": 5, "claim": "Bees avoid flowers.",
         "evidence": {"2": [{"sentences": [0], "label": "CONTRADICT"}]}, "cited_doc_ids": [2]},
        {"id": 6, "claim": "Honey is made of salt.", "evidence": {}, "cited_doc_ids": [3]},
    ]  # fmt: skip
    with tarfile.open(path, "w:gz") as tar:
        for name, rows in (
            ("data/corpus.jsonl", corpus),
            ("data/claims_train.jsonl", train),
            ("data/claims_dev.jsonl", dev),
        ):
            data = "".join(json.dumps(r) + "\n" for r in rows).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_load_pairs_labels_each_cited_abstract(tmp_path: Path) -> None:
    pairs = load_pairs(_archive(tmp_path / "data.tar.gz"))
    assert label_counts(pairs) == {
        "train": {"SUPPORT": 1, "CONTRADICT": 1, "NEI": 2},
        "dev": {"SUPPORT": 1, "CONTRADICT": 1, "NEI": 1},
    }
    support = pairs[0]
    assert support.premise("abstract") == "Glaciers\nGlaciers retreat in warm summers. Ice is cold."
    assert support.premise("rationale") == "Glaciers\nGlaciers retreat in warm summers."
    nei = next(p for p in pairs if p.claim_id == 2 and p.doc_id == "3")
    assert nei.label == "NEI" and nei.premise("rationale") == nei.premise("abstract")


def test_load_pairs_rejects_a_bad_archive(tmp_path: Path) -> None:
    path = tmp_path / "bad.tar.gz"
    with tarfile.open(path, "w:gz"):
        pass
    with pytest.raises(InvalidInputError, match="no member"):
        load_pairs(path)


class OracleNLI:
    model = "oracle"

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScore]:
        result = []
        for premise, hypothesis in pairs:
            words = set(premise.lower().replace(".", " ").split())
            if "never" in hypothesis or "avoid" in hypothesis:
                result.append(EntailmentScore(0.05, 0.9, 0.05))
            elif {"glaciers", "retreat"} <= words and "glaciers" in hypothesis.lower():
                result.append(EntailmentScore(0.9, 0.02, 0.08))
            else:
                result.append(EntailmentScore(0.1, 0.1, 0.8))
        return result


def test_evaluate_and_render(tmp_path: Path) -> None:
    pairs = load_pairs(_archive(tmp_path / "data.tar.gz"))
    checkers = [lexical_checker(), nli_checker("oracle", OracleNLI())]
    results, rows = evaluate(pairs, checkers)
    oracle = results["oracle"]
    assert oracle["dev"]["supported_auroc"] == 1.0
    assert oracle["dev"]["contradiction_auroc"] == 1.0
    assert oracle["dev"]["accepted"] == {"SUPPORT": 1.0, "CONTRADICT": 0.0, "NEI": 0.0}
    assert "dev_auroc_vs_baseline" in oracle and "dev_auroc_vs_baseline" not in results["lexical"]
    assert "contradiction_auroc" not in results["lexical"]["dev"]
    assert len(rows) == len(pairs) and rows[0]["oracle"]["support"] == 0.9
    manifest = {
        "started_at": "now",
        "pairs": {"train": 4, "dev": 3},
        "labels": label_counts(pairs),
    }
    summary = render(manifest, results)
    assert "| oracle | 1.000 |" in summary and "| lexical |" in summary


def test_answer_summary_reports_entailed_citations() -> None:
    base = {
        "status": "answered",
        "answerable": True,
        "valid_citations": 2,
        "invalid_citations": 0,
        "context_tokens": 10,
        "citation_lexical_support": [0.9],
        "prompt_tokens": 1,
        "completion_tokens": 1,
    }
    summary = summarize_answers([{**base, "citation_entailed": [True, False]}, {**base}])
    assert summary["entailed_citation_rate"] == 0.5
    assert summarize_answers([base])["entailed_citation_rate"] is None
