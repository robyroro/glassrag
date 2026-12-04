"""Answer-quality benchmark pieces: stratified sampling, answer scores per query, Ollama think."""

from __future__ import annotations

import json
import random
from pathlib import Path

import httpx
import pytest

from rag_engine.config import GenerationSettings
from rag_engine.core.models import ChatMessage, GenerationOptions
from rag_engine.evaluation.datasets import EvalDataset, EvalQuery
from rag_engine.evaluation.reports import answer_scores
from rag_engine.factory import build_generator
from rag_engine.generation.providers import OllamaProvider


def dataset(answerable: int, unanswerable: int) -> EvalDataset:
    queries = [EvalQuery(f"a{i}", "q") for i in range(answerable)]
    queries += [EvalQuery(f"u{i}", "q", answerable=False) for i in range(unanswerable)]
    return EvalDataset("d", Path(), "test", (), tuple(queries), {}, "f")


def test_sampling_all_answerable_is_unchanged() -> None:
    data = dataset(50, 0)
    expected = sorted(random.Random(7).sample(range(50), 10))
    assert [q.id for q in data.sample(10, 7).queries] == [f"a{i}" for i in expected]
    assert data.sample(0, 7) is data and data.sample(50, 7) is data


def test_sampling_is_stratified_with_unanswerable_queries() -> None:
    data = dataset(90, 10)
    default = data.sample(20, 3).queries
    assert sum(not q.answerable for q in default) == 2  # their share, rounded
    chosen = data.sample(20, 3, unanswerable=8).queries
    assert sum(not q.answerable for q in chosen) == 8 and len(chosen) == 20
    capped = data.sample(20, 3, unanswerable=50).queries
    assert sum(not q.answerable for q in capped) == 10 and len(capped) == 20
    assert data.sample(20, 3, unanswerable=8).queries == chosen  # reproducible
    order = [q.id for q in chosen]
    assert order == [q.id for q in data.queries if q.id in set(order)]  # dataset order kept


def test_answer_scores() -> None:
    assert answer_scores(None) == {}
    answered = {"status": "answered", "answerable": True, "token_f1": 0.5, "exact_match": 0.0,
                "contains_answer": 1.0}  # fmt: skip
    assert answer_scores(answered) == {
        "token_f1": 0.5, "exact_match": 0.0, "contains_answer": 1.0, "false_abstention": 0.0,
    }  # fmt: skip
    declined = {"status": "abstained", "answerable": False}
    assert answer_scores(declined) == {"correct_abstention": 1.0}
    assert answer_scores({"status": "unsupported", "answerable": False}) == {
        "correct_abstention": 0.0
    }


def test_ollama_think_flag() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "ok"}, "done_reason": "stop"})

    messages = [ChatMessage(role="user", content="hi")]
    options = GenerationOptions(temperature=0.0, max_tokens=8)
    for think in (None, False, True):
        provider = OllamaProvider(
            model="m",
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(handler),
            think=think,
        )
        provider.generate(messages, options)
    assert "think" not in seen[0] and seen[1]["think"] is False and seen[2]["think"] is True
    built = build_generator(GenerationSettings(provider="ollama", model="m", think=False))
    assert isinstance(built, OllamaProvider) and built._think is False


def test_think_is_ollama_only() -> None:
    with pytest.raises(ValueError, match="ollama provider only"):
        GenerationSettings(provider="openai_compatible", model="m", base_url="http://x", think=True)
