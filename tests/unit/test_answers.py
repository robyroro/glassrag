"""Answer scoring shared by the benchmark runner and live evaluation."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.answers import answer_record, summarize_answers

DOC = b"# Errors\n\nECONNRESET means the peer reset the TCP connection with an RST segment."


@pytest.fixture
def engines() -> Iterator[list[RAGEngine]]:
    made: list[RAGEngine] = []
    yield made
    for rag in made:
        rag.close()


def engine(tmp_path: Path, made: list[RAGEngine], reply: str) -> RAGEngine:
    rag = make_engine(tmp_path / f"e{len(made)}", generator=FakeGenerator(reply))
    made.append(rag)
    rag.create_collection("docs")
    rag.create_collection("empty")
    rag.ingest_sources(
        "docs", [IngestionSource(data=DOC, filename="errors.md", source_key="errors.md")]
    )
    return rag


def test_record_of_an_answered_question(tmp_path: Path, engines: list[RAGEngine]) -> None:
    rag = engine(tmp_path, engines, "The peer reset the TCP connection [1].")
    answer = rag.query("What is ECONNRESET?", "docs")
    record = answer_record(answer, answerable=True, references=["reset the TCP connection"])
    assert record["status"] == "answered" and record["answerable"] is True
    assert record["valid_citations"] == 1 and record["invalid_citations"] == 0
    assert len(record["citation_lexical_support"]) == 1
    assert record["contains_answer"] == 1.0 and record["exact_match"] == 0.0
    # The answer keeps its "[1]" marker; normalization turns it into an extra token "1".
    assert record["token_f1"] == pytest.approx(0.75)
    assert record["prompt_tokens"] == 10 and record["completion_tokens"] == 5
    assert record["generation_latency_ms"] is not None


def test_abstention_scores_zero_and_unsupported_is_reported(
    tmp_path: Path, engines: list[RAGEngine]
) -> None:
    rag = engine(tmp_path, engines, "No citation here.")
    abstained = answer_record(
        rag.query("What is ECONNRESET?", "empty"), answerable=True, references=["reset"]
    )
    assert abstained["status"] == "abstained"
    assert abstained["contains_answer"] == 0.0 and abstained["exact_match"] == 0.0
    assert abstained["prompt_tokens"] == 0 and abstained["generation_latency_ms"] is None
    unsupported = answer_record(
        rag.query("What is ECONNRESET?", "docs"), answerable=True, references=[]
    )
    assert unsupported["status"] == "unsupported" and "contains_answer" not in unsupported
    unanswerable = answer_record(
        rag.query("What is ECONNRESET?", "docs"), answerable=False, references=["reset"]
    )
    assert "exact_match" not in unanswerable and unanswerable["answerable"] is False


def make_record(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "answered",
        "text": "",
        "answerable": True,
        "valid_citations": 0,
        "invalid_citations": 0,
        "context_tokens": 0,
        "citation_lexical_support": [],
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "generation_latency_ms": None,
    }
    return base | fields


def test_summary_of_records() -> None:
    records = [
        make_record(
            valid_citations=3,
            citation_lexical_support=[0.9, 0.5, 0.2],
            context_tokens=20,
            prompt_tokens=10,
            completion_tokens=5,
            exact_match=1.0,
            token_f1=1.0,
            contains_answer=1.0,
        ),
        make_record(status="abstained", exact_match=0.0, token_f1=0.0, contains_answer=0.0),
        make_record(
            status="unsupported",
            invalid_citations=1,
            context_tokens=10,
            prompt_tokens=10,
            completion_tokens=5,
        ),
        make_record(status="abstained", answerable=False),
        make_record(status="answered", answerable=False),
    ]
    assert summarize_answers(records) == {
        "answers": 5,
        "answerable": 3,
        "unanswerable": 2,
        "scored_answers": 2,
        "exact_match": 0.5,
        "token_f1": 0.5,
        "contains_answer": 0.5,
        "contains_answer_when_answered": 1.0,
        "citation_validity": 0.75,
        "mean_citation_lexical_support": 0.5333,
        "low_support_citation_rate": 0.3333,
        "entailed_citation_rate": None,
        "unsupported_rate": 0.3333,
        "false_abstention_rate": 0.3333,
        "correct_abstention_rate": 0.5,
        "mean_context_tokens": 6.0,
        "prompt_tokens": 20,
        "completion_tokens": 10,
    }


def test_summary_without_records() -> None:
    summary = summarize_answers([])
    assert summary["answers"] == 0 and summary["contains_answer"] is None
    assert summary["citation_validity"] is None and summary["prompt_tokens"] == 0
