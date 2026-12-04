from __future__ import annotations

import pytest

from rag_engine.evaluation.evidence import (
    LocatedEvidence,
    SelectedChunk,
    coverage,
    evidence_metrics,
    locate,
    locate_evidence,
    select,
)

TEXT = "Intro\n\nAlpha beta gamma.\n\nThe answer is forty two.\n\nClosing words here."


def test_locate_is_whitespace_tolerant() -> None:
    start, end = locate(TEXT, "The answer is forty two.")  # type: ignore[misc]
    assert TEXT[start:end] == "The answer is forty two."
    assert locate(TEXT, "  The   answer\nis forty two. ") == (start, end)
    assert locate("a  b\n c", "a b c") == (0, 7)
    assert locate(TEXT, "missing passage") is None
    assert locate(TEXT, "   ") is None


def test_locate_evidence_per_annotator() -> None:
    found = locate_evidence(
        [["Alpha beta gamma.", "not there"], ["nowhere"], ["Closing words here."]],
        {"d1": "other text", "d2": TEXT},
    )
    assert found.passages == 4 and found.unlocated == 2
    assert [len(s) for s in found.sets] == [1, 1]
    assert found.sets[0][0][0] == "d2"


def _chunk(doc: str, start: int, end: int, tokens: int) -> SelectedChunk:
    return SelectedChunk(document=doc, char_start=start, char_end=end, token_count=tokens)


def test_select_fills_the_budget_and_cuts_the_last_chunk() -> None:
    chunks = [_chunk("a", 0, 100, 10), _chunk("b", 0, 40, 4), _chunk("a", 200, 300, 10)]
    assert select(chunks, 10) == {"a": [(0, 100)]}
    assert select(chunks, 12) == {"a": [(0, 100)], "b": [(0, 20)]}
    assert select(chunks, 19) == {"a": [(0, 100), (200, 250)], "b": [(0, 40)]}
    assert select(chunks, 100) == {"a": [(0, 100), (200, 300)], "b": [(0, 40)]}
    assert select([_chunk("a", 5, 5, 3), _chunk("a", 0, 10, 0)], 10) == {}


def test_coverage_merges_overlapping_spans() -> None:
    spans = {"a": [(0, 10), (5, 15), (30, 40)]}
    assert coverage(spans, "a", 0, 20) == pytest.approx(15 / 20)
    assert coverage(spans, "a", 30, 35) == 1.0
    assert coverage(spans, "b", 0, 10) == 0.0
    assert coverage(spans, "a", 7, 7) == 0.0


def test_evidence_metrics_take_the_best_annotator() -> None:
    evidence = LocatedEvidence(
        sets=((("a", 0, 100), ("a", 500, 600)), (("a", 200, 300),)),
        passages=3,
        unlocated=0,
    )
    chunks = [_chunk("a", 0, 100, 10), _chunk("a", 200, 260, 6), _chunk("b", 0, 50, 5)]
    metrics = evidence_metrics(chunks, evidence, [5, 10, 16])
    # budget 5: half of the first chunk -> annotator 1 covers 50/200 of its evidence
    assert metrics["evidence_recall@5"] == pytest.approx(0.25)
    assert metrics["evidence_hit@5"] == 1.0  # one passage is exactly half covered
    assert metrics["evidence_recall@10"] == pytest.approx(0.5)
    # budget 16: annotator 2's single passage is 60% covered, annotator 1 still 50%
    assert metrics["evidence_recall@16"] == pytest.approx(0.6)
    assert evidence_metrics([], evidence, [8]) == {
        "evidence_recall@8": 0.0,
        "evidence_hit@8": 0.0,
    }
