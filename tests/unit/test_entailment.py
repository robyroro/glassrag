from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from test_context_and_grounding import hit

from helpers import make_engine
from rag_engine.config import Settings
from rag_engine.core.models import AnswerStatus, AssembledContext, ContextItem
from rag_engine.factory import build_entailment
from rag_engine.grounding.citations import check_grounding
from rag_engine.grounding.entailment import EntailmentScore, OnnxEntailment, premise_windows


class KeywordNLI:
    """Entails when the hypothesis' last word is in the premise; contradicts on "not"."""

    model = "keyword-nli"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScore]:
        self.calls.extend(pairs)
        scores = []
        for premise, hypothesis in pairs:
            word = hypothesis.rstrip(".").split()[-1].lower()
            if "not" in hypothesis.lower().split():
                scores.append(EntailmentScore(0.02, 0.9, 0.08))
            elif word in premise.lower():
                scores.append(EntailmentScore(0.95, 0.01, 0.04))
            else:
                scores.append(EntailmentScore(0.1, 0.1, 0.8))
        return scores


def context(*texts: str) -> AssembledContext:
    items = tuple(
        ContextItem(
            marker=i,
            chunk=hit(i, text).chunk,
            text=text,
            token_count=len(text.split()),
            truncated=False,
            retrieval_rank=i,
            retrieval_score=1.0,
            score_kind="rrf",
        )
        for i, text in enumerate(texts, 1)
    )
    return AssembledContext(items=items, token_count=10, budget_tokens=100)


CTX = context("TCP opens connections with a handshake.", "UDP sends datagrams.")


def test_citations_get_entailment_scores() -> None:
    scorer = KeywordNLI()
    answer = "TCP starts with a handshake [1]. UDP has no handshake [2]."
    check = check_grounding(answer, CTX, "q", entailment=scorer)
    first, second = check.citations
    assert (first.entailment, first.entailed) == (0.95, True)
    assert (second.entailment, second.entailed) == (0.1, False)
    assert check.status is AnswerStatus.ANSWERED
    # Premises carry the document title, like the lexical support check.
    assert scorer.calls[0][0].startswith("Title d1\n")


def test_lowest_entailment_and_highest_contradiction_over_citing_sentences() -> None:
    answer = "TCP uses a handshake [1]. TCP is not reliable [1]. Something about datagrams [1]."
    (citation,) = check_grounding(answer, CTX, "q", entailment=KeywordNLI()).citations
    assert citation.entailment == 0.02 and citation.contradiction == 0.9
    assert citation.entailed is False


def test_enforce_marks_answers_without_an_entailed_citation_unsupported() -> None:
    answer = "Bananas are yellow [1]."
    lenient = check_grounding(answer, CTX, "q", entailment=KeywordNLI())
    assert lenient.status is AnswerStatus.ANSWERED and lenient.citations[0].entailed is False
    strict = check_grounding(answer, CTX, "q", entailment=KeywordNLI(), enforce=True)
    assert strict.status is AnswerStatus.UNSUPPORTED
    assert strict.abstain_reason == "no citation is entailed by its source"
    assert strict.citations  # still reported, for inspection
    entailed = check_grounding("A handshake [1].", CTX, "q", entailment=KeywordNLI(), enforce=True)
    assert entailed.status is AnswerStatus.ANSWERED


def test_without_a_scorer_nothing_changes() -> None:
    (citation,) = check_grounding("A handshake [1].", CTX, "q").citations
    assert citation.entailment is None and citation.entailed is None


def test_premise_windows() -> None:
    text = "One is here. Two is there. Three is far."
    assert premise_windows(text, 2) == ["One is here. Two is there.", "Two is there. Three is far."]
    assert premise_windows(text, 5) == [text]
    assert premise_windows("   ", 2) == []


def test_window_aggregation_takes_best_entailment_and_worst_contradiction() -> None:
    model = OnnxEntailment("x", premise="sentences", window_sentences=1)
    model._labels = {"contradiction": 0, "entailment": 1, "neutral": 2}
    rows = {
        "A one.": [0.1, 0.2, 0.7],
        "B two.": [0.6, 0.3, 0.1],
        "C three.": [0.05, 0.9, 0.05],
    }

    def infer(pairs: Sequence[tuple[str, str]]) -> np.ndarray:
        return np.array([rows[premise] for premise, _ in pairs])

    model._infer = infer  # type: ignore[method-assign]
    (score,) = model.score([("A one. B two. C three.", "h")])
    assert score == EntailmentScore(entailment=0.9, contradiction=0.6, neutral=0.05)
    model._premise = "passage"
    rows["A one. B two. C three."] = [0.2, 0.5, 0.3]
    assert model.score([("A one. B two. C three.", "h")])[0].entailment == 0.5
    assert model.score([]) == []


def test_factory_and_engine_wiring(tmp_path: Path) -> None:
    assert build_entailment(Settings(data_dir=tmp_path)) is None
    scorer = build_entailment(Settings(data_dir=tmp_path, grounding={"entailment": "onnx"}))  # type: ignore[arg-type]
    assert isinstance(scorer, OnnxEntailment) and scorer.model.endswith("nli-deberta-v3-xsmall")
    engine = make_engine(tmp_path, grounding={"entailment": "onnx", "premise": "passage"})
    try:
        assert isinstance(engine.entailment, OnnxEntailment)
        before = engine.entailment
        engine.reconfigure(engine.settings, reranker=None, generator=None)
        assert engine.entailment is before  # unchanged settings keep the loaded model
    finally:
        engine.close()


@pytest.mark.models
def test_real_nli_model(tmp_path: Path) -> None:  # pragma: no cover - downloads ~290 MB
    model = OnnxEntailment("cross-encoder/nli-deberta-v3-xsmall", cache_dir=tmp_path)
    premise = "The museum opens at nine. Glaciers retreat when summers get warmer."
    entailed, contradicted = model.score(
        [
            (premise, "Warm summers make glaciers retreat."),
            (premise, "Glaciers grow in warm summers."),
        ]
    )
    assert entailed.entailment > 0.5 > contradicted.entailment
    assert contradicted.contradiction > 0.5
