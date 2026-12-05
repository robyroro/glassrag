from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine.core.errors import ConfigurationError, ProviderError
from rag_engine.core.models import ChatMessage
from rag_engine.engine import RAGEngine
from rag_engine.retrieval.multistep import (
    SCORE_KIND,
    fuse_rounds,
    parse_follow_up,
)

DOCUMENTS = {
    "film.txt": "Midnight Harbor is a 1998 film directed by Ana Petrescu.",
    "director.txt": "Ana Petrescu is a Romanian filmmaker born in Cluj.",
    "bees.txt": "Bees pollinate flowers in spring.",
    "pasta.txt": "Boil pasta in salted water before serving.",
    "glacier.txt": "Glaciers retreat as summer temperatures rise.",
}
QUESTION = "Which country is the director of Midnight Harbor from?"


@pytest.mark.parametrize(
    ("reply", "query", "reason"),
    [
        ("Ana Petrescu nationality", "Ana Petrescu nationality", "query"),
        (
            'Query: "Ana Petrescu nationality".\nBecause the passages...',
            "Ana Petrescu nationality",
            "query",
        ),
        ("Search query - Ana Petrescu", "Ana Petrescu", "query"),
        ("**Follow-up query:** birthplace of Ana Petrescu?", "birthplace of Ana Petrescu", "query"),
        ("<think>The film names the director.</think>\nAna Petrescu", "Ana Petrescu", "query"),
        # qwen2.5:7b sometimes appends NONE after the query: keep the query, drop the NONE.
        ("Phylica origin NONE", "Phylica origin", "query"),
        (
            "TimeCamp enables invoices from a seller to a buyer. NONE",
            "TimeCamp enables invoices from a seller to a buyer",
            "query",
        ),
        ("Stephanocereus origin - NONE", "Stephanocereus origin", "query"),
        ('"Spyder Turner backup groups" (NONE)', "Spyder Turner backup groups", "query"),
        ("songs recorded by None of the Above", "songs recorded by None of the Above", "query"),
        ("NONE", None, "none"),
        ("None.", None, "none"),
        ("none - the passages are enough", None, "none"),
        ("   \n  ", None, "empty"),
        ('""', None, "empty"),
        ("x" * 201, None, "unusable"),
    ],
)
def test_parse_follow_up(reply: str, query: str | None, reason: str) -> None:
    parsed = parse_follow_up(reply)
    assert (parsed.query, parsed.reason) == (query, reason)


def test_quota_merge_places_follow_up_hits() -> None:
    from rag_engine.retrieval.multistep import quota_merge

    engine_hits = {name: _hit(name) for name in "abcdefgxyz"}
    first = [engine_hits[c] for c in "abcdefg"]
    second = [engine_hits[c] for c in "xbyz"]
    merged = quota_merge([first, second], follow_up_k=3, limit=6)
    # Turns: a, x, b, (b again: kept once), c, y, d ... the follow-up's top 3 (x, b, y) all fit.
    assert [h.chunk.id for h in merged] == ["a", "x", "b", "c", "y", "d"]
    assert [h.chunk.id for h in quota_merge([first], follow_up_k=3, limit=3)] == ["a", "b", "c"]
    assert quota_merge([], follow_up_k=3, limit=3) == []


def _hit(chunk_id: str):  # type: ignore[no-untyped-def]
    from rag_engine.core.models import ChunkMetadata, DocumentChunk, RetrievedChunk, SourceLocation

    metadata = ChunkMetadata.model_construct(document_id="d", document_title="t",
                                             location=SourceLocation.model_construct())  # fmt: skip
    chunk = DocumentChunk.model_construct(id=chunk_id, collection="c", text="x", metadata=metadata)
    return RetrievedChunk(chunk=chunk, rank=1, score=1.0, score_kind="k")


def test_fuse_rounds_interleaves_and_rewards_agreement() -> None:
    fused = fuse_rounds([["a", "b", "c"], ["d", "b"]], k=60)
    assert [chunk_id for chunk_id, _ in fused] == ["b", "a", "d", "c"]
    # Ties keep round order, then rank order.
    assert [c for c, _ in fuse_rounds([["a"], ["b"]], k=60)] == ["a", "b"]


def _engine(tmp_path: Path, generator: FakeGenerator | None, **retrieval: object) -> RAGEngine:
    engine = make_engine(
        tmp_path,
        generator=generator,
        retrieval={"top_k": 2, "multi_step": {"max_steps": 3}, **retrieval},
    )
    engine.create_collection("c")
    for name, text in DOCUMENTS.items():
        engine.ingest_bytes("c", text.encode(), name)
    return engine


def _replies(*texts: str) -> FakeGenerator:
    remaining = list(texts)

    def respond(_messages: Sequence[ChatMessage]) -> str:
        return remaining.pop(0) if remaining else "NONE"

    return FakeGenerator(respond)


def _titles(engine: RAGEngine, result: object) -> list[str]:
    return [hit.chunk.metadata.document_title for hit in result.hits]  # type: ignore[attr-defined]


def test_follow_up_round_finds_the_second_passage(tmp_path: Path) -> None:
    generator = _replies("Ana Petrescu Romanian filmmaker born")
    engine = _engine(tmp_path, generator)
    try:
        single = engine.retrieve(QUESTION, "c", multi_step=False)
        assert single.trace.stage("multi_step") is None
        assert not generator.calls  # single-step never calls the model
        multi = engine.retrieve(QUESTION, "c", multi_step=True)
        stage = multi.trace.stage("multi_step")
        assert stage is not None
        rounds = stage.detail["rounds"]
        assert [r["query"] for r in rounds] == [QUESTION, "Ana Petrescu Romanian filmmaker born"]
        assert rounds[0]["generation_ms"] is None and rounds[1]["generation_ms"] is not None
        assert stage.detail["stop_reason"] == "none"  # the third reply is NONE
        assert len(generator.calls) == 2
        assert len(multi.hits) == 2  # cut to top_k like single-step retrieval
        assert {h.score_kind for h in multi.hits} == {SCORE_KIND}
        assert [h.rank for h in multi.hits] == [1, 2]
        assert "director" in _titles(engine, multi)
        assert {h.stage_scores["round"] for h in multi.hits} <= {1.0, 2.0}
        assert [c.chunk_id for c in stage.candidates] == [h.chunk.id for h in multi.hits]
        # The prompt shows the question and titled passages, and asks for a query or NONE.
        prompt = generator.calls[0][-1].content
        assert QUESTION in prompt and "[1] " in prompt and "NONE" in prompt
        assert multi.trace.total_latency_ms >= stage.latency_ms
    finally:
        engine.close()


def test_stop_rules(tmp_path: Path) -> None:
    generator = _replies("NONE")
    engine = _engine(tmp_path, generator)
    try:
        single = engine.retrieve(QUESTION, "c", multi_step=False)
        stopped = engine.retrieve(QUESTION, "c", multi_step=True)
        stage = stopped.trace.stage("multi_step")
        assert stage is not None and stage.detail["stop_reason"] == "none"
        assert len(stage.detail["rounds"]) == 1
        # One round only: the single-step result, scores and all.
        assert [(h.chunk.id, h.score) for h in stopped.hits] == [
            (h.chunk.id, h.score) for h in single.hits
        ]
    finally:
        engine.close()

    for replies, reason, rounds in (
        ((f"  {QUESTION.upper()} ",), "repeated", 1),
        (("bees", "glaciers", "pasta"), "max_steps", 3),
        (("bees", "BEES"), "repeated", 2),
    ):
        engine = _engine(tmp_path / reason / str(rounds), _replies(*replies))
        try:
            stage = engine.retrieve(QUESTION, "c", multi_step=True).trace.stage("multi_step")
            assert stage is not None
            assert (stage.detail["stop_reason"], len(stage.detail["rounds"])) == (reason, rounds)
        finally:
            engine.close()


def test_generation_failure_keeps_the_rounds_done(tmp_path: Path) -> None:
    calls = 0

    def respond(_messages: Sequence[ChatMessage]) -> str:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise ProviderError("fake", "model down")
        return "Ana Petrescu"

    engine = _engine(tmp_path, FakeGenerator(respond))
    try:
        result = engine.retrieve(QUESTION, "c", multi_step=True)
        stage = result.trace.stage("multi_step")
        assert stage is not None and stage.detail["stop_reason"] == "generation_failed"
        assert len(stage.detail["rounds"]) == 2
        assert any("generation failed (provider_error)" in w for w in result.trace.warnings)
        assert result.hits
    finally:
        engine.close()


def test_configured_default_and_missing_generator(tmp_path: Path) -> None:
    generator = _replies("Ana Petrescu")
    engine = _engine(tmp_path / "on", generator, multi_step={"enabled": True, "max_steps": 2})
    try:
        assert engine.retrieve(QUESTION, "c").trace.stage("multi_step") is not None
        assert engine.retrieve(QUESTION, "c", multi_step=False).trace.stage("multi_step") is None
        answer = engine.query(QUESTION, "c")
        assert answer.retrieval.trace.stage("multi_step") is not None
        streamed = list(engine.stream_query(QUESTION, "c", multi_step=False))
        assert streamed[0].data.trace.stage("multi_step") is None  # type: ignore[union-attr]
    finally:
        engine.close()
    engine = _engine(tmp_path / "off", None)
    try:
        with pytest.raises(ConfigurationError, match="multi-step retrieval needs a generation"):
            engine.retrieve(QUESTION, "c", multi_step=True)
        assert engine.retrieve(QUESTION, "c").hits  # off by default: no generator needed
    finally:
        engine.close()


def test_prompt_interleaves_rounds_and_clips_passages(tmp_path: Path) -> None:
    from rag_engine.retrieval.multistep import follow_up_messages, interleave

    assert "(none)" in follow_up_messages("q", [], passage_words=10)[-1].content
    engine = _engine(tmp_path, None)
    try:
        first = engine.retrieve(QUESTION, "c", top_k=3).hits
        second = engine.retrieve("bees pollinate", "c", top_k=3).hits
    finally:
        engine.close()
    mixed = interleave([first, second], 3)
    assert [h.chunk.id for h in mixed[:2]] == [first[0].chunk.id, second[0].chunk.id]
    assert len({h.chunk.id for h in mixed}) == 3
    content = follow_up_messages(QUESTION, mixed[:1], passage_words=5)[-1].content
    shown = content.split("[1] ", 1)[1].splitlines()[0]
    assert shown.endswith(" ...") and len(shown.split(":", 1)[1].split()) == 6  # 5 words + ...
