"""The answerability check: the model is asked whether the sources answer before it answers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine.core.models import AnswerStatus, ChatMessage
from rag_engine.engine import RAGEngine
from rag_engine.grounding.prompts import (
    ABSTAIN_TOKEN,
    ANSWERABILITY_INSTRUCTION,
    build_answerability_messages,
    build_messages,
    parse_answerability,
)

DOC = "# Errors\n\nECONNRESET means the connection was reset by the peer.\n"
QUESTION = "What does ECONNRESET mean?"


@pytest.mark.parametrize(
    ("reply", "answerable"),
    [
        ("YES", True),
        ("Yes.", True),
        ("NO", False),
        ("No.", False),
        ("**NO**", False),
        ("none", False),
        (ABSTAIN_TOKEN, False),
        ("Not sure", True),  # unclear replies answer as usual
        ("", True),
    ],
)
def test_parse_answerability(reply: str, answerable: bool) -> None:
    assert parse_answerability(reply) is answerable


def _engine(
    tmp_path: Path, check_reply: str, *, check: bool = True
) -> tuple[RAGEngine, FakeGenerator]:
    def respond(messages: Sequence[ChatMessage]) -> str:
        if messages[-1].content.endswith(ANSWERABILITY_INSTRUCTION):
            return check_reply
        return "It was reset by the peer [1]."

    generator = FakeGenerator(respond)
    engine = make_engine(tmp_path, generator=generator, grounding={"answerability_check": check})
    engine.create_collection("c")
    engine.ingest_bytes("c", DOC.encode(), "errors.md")
    return engine, generator


def test_check_messages_append_the_question_to_the_answer_prompt(tmp_path: Path) -> None:
    engine, _ = _engine(tmp_path, "YES")
    context = engine.assembler.assemble(engine.retrieve(QUESTION, "c").hits, query=QUESTION)
    answer_messages = build_messages(QUESTION, context)
    check_messages = build_answerability_messages(QUESTION, context)
    assert check_messages[0] == answer_messages[0]
    assert (
        check_messages[1].content == f"{answer_messages[1].content}\n\n{ANSWERABILITY_INSTRUCTION}"
    )


def test_declines_when_the_model_says_no(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "NO")
    answer = engine.query(QUESTION, "c")
    assert answer.status is AnswerStatus.ABSTAINED
    assert answer.abstain_reason == "the model judged that the sources do not answer the question"
    assert answer.answerability is not None and not answer.answerability.answerable
    assert answer.answerability.reply == "NO"
    assert answer.generation is None and answer.context.items
    assert len(generator.calls) == 1


def test_answers_when_the_model_says_yes(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "YES")
    answer = engine.query(QUESTION, "c")
    assert answer.status is AnswerStatus.ANSWERED
    assert answer.answerability is not None and answer.answerability.answerable
    assert answer.generation is not None
    assert len(generator.calls) == 2


def test_off_by_default_and_per_request(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "NO", check=False)
    answer = engine.query(QUESTION, "c")
    assert answer.status is AnswerStatus.ANSWERED and answer.answerability is None
    assert len(generator.calls) == 1
    declined = engine.query(QUESTION, "c", answerability_check=True)
    assert declined.status is AnswerStatus.ABSTAINED
    assert engine.uses_answerability_check(None) is False


def test_request_can_turn_the_check_off(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "NO")
    answer = engine.query(QUESTION, "c", answerability_check=False)
    assert answer.status is AnswerStatus.ANSWERED and len(generator.calls) == 1


def test_stream_declines_without_generating(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "NO")
    events = list(engine.stream_query(QUESTION, "c"))
    assert [e.type for e in events] == ["retrieval", "context", "answer"]
    assert events[-1].data.status is AnswerStatus.ABSTAINED
    assert len(generator.calls) == 1


def test_stream_answers_after_a_yes(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "YES")
    events = list(engine.stream_query(QUESTION, "c"))
    assert "delta" in {e.type for e in events}
    answer = events[-1].data
    assert answer.status is AnswerStatus.ANSWERED and answer.answerability.answerable
    assert len(generator.calls) == 2


def test_no_check_without_evidence(tmp_path: Path) -> None:
    engine, generator = _engine(tmp_path, "YES")
    engine.create_collection("empty")
    answer = engine.query(QUESTION, "empty")
    assert answer.abstain_reason == "no relevant evidence was retrieved"
    assert answer.answerability is None and not generator.calls
