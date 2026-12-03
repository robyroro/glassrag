"""Live evaluation against an in-process engine with offline models."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine, __version__
from rag_engine.core.errors import (
    ConfigurationError,
    ConflictError,
    EvaluationBusyError,
    GenerationError,
    InvalidInputError,
)
from rag_engine.core.models import ChatMessage
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.live import LiveEvaluator, RunParams
from rag_engine.evaluation.sets import EvalItem

DOCS = {
    "errors.md": "# Errors\n\nECONNRESET means the peer reset the TCP connection.",
    "timeouts.md": "# Timeouts\n\nETIMEDOUT means the peer did not answer in time.",
    "keys.md": "# Keys\n\nAPI keys are rotated every ninety days.",
}
RESET = EvalItem(
    id="reset",
    question="What does ECONNRESET mean?",
    relevant={"errors.md": 1},
    answers=["reset the TCP connection"],
)
TIMEOUT = EvalItem(
    id="timeout",
    question="What does ETIMEDOUT mean?",
    relevant={"timeouts.md": 1, "gone.md": 1},
    answers=["did not answer in time"],
)
UNANSWERABLE = EvalItem(id="quokka", question="quokka zebra habitat", answerable=False)
SPARSE: dict[str, Any] = {"mode": "sparse", "k_values": [1, 3]}
REPLY = "The peer reset the TCP connection [1]."

Prepared = tuple[RAGEngine, LiveEvaluator, str]


@pytest.fixture
def prepare(tmp_path: Path) -> Iterator[Callable[..., Prepared]]:
    engines: list[RAGEngine] = []

    def build(
        generator: FakeGenerator | None = None,
        items: Sequence[EvalItem] = (RESET, TIMEOUT, UNANSWERABLE),
    ) -> Prepared:
        rag = make_engine(tmp_path / f"e{len(engines)}", generator=generator)
        engines.append(rag)
        rag.create_collection("docs")
        rag.ingest_sources(
            "docs",
            [
                IngestionSource(data=text.encode(), filename=key, source_key=key)
                for key, text in DOCS.items()
            ],
        )
        evaluator = LiveEvaluator(rag)
        created = evaluator.create_set("docs", "smoke", None, list(items))
        return rag, evaluator, created["id"]

    yield build
    for rag in engines:
        rag.close()


def run(evaluator: LiveEvaluator, set_id: str, **params: Any) -> dict[str, Any]:
    started = evaluator.start("docs", set_id, RunParams(**params))
    evaluator.execute(started["id"])
    return evaluator.require_run("docs", started["id"])


def fail_on(word: str) -> Callable[[Sequence[ChatMessage]], str]:
    def respond(messages: Sequence[ChatMessage]) -> str:
        question = messages[-1].content.rsplit("Question: ", 1)[-1]
        if word in question:
            raise GenerationError("fake", "timeout", "the model timed out")
        return REPLY

    return respond


def test_retrieval_run_scores_each_question(prepare: Callable[..., Prepared]) -> None:
    rag, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    assert result["status"] == "completed" and result["processed"] == 3
    assert result["errors"] == 0
    reset, timeout, quokka = evaluator.results("docs", result["id"])
    assert reset["ranked_documents"][0]["source_key"] == "errors.md"
    assert reset["metrics"]["recall@1"] == 1.0 and reset["first_relevant_rank"] == 1
    assert timeout["metrics"]["recall@1"] == 0.5
    assert timeout["metrics"]["ndcg@3"] == pytest.approx(0.6131, abs=1e-4)
    assert timeout["missing_documents"] == ["gone.md"]
    assert quokka["metrics"] is None and quokka["first_relevant_rank"] is None

    aggregates = result["aggregates"]
    assert aggregates["questions"] == 3 and aggregates["judged"] == 2
    assert aggregates["partial"] is False and aggregates["retrieval"]["recall@1"] == 0.75
    assert "retrieval_total" in aggregates["latency"] and "answers" not in aggregates

    snapshot = result["snapshot"]
    assert snapshot["documents"] == 3 and snapshot["embedding"]["provider"] == "hashing"
    assert snapshot["generation"] is None and snapshot["rag_engine"] == __version__
    assert snapshot["collection_revision"] == rag.store.collection_revision("docs")


def test_create_set_reports_missing_documents(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, _ = prepare()
    created = evaluator.create_set("docs", " second ", "only timeouts", [TIMEOUT])
    assert created["name"] == "second" and created["item_count"] == 1
    assert created["missing_documents"] == [{"source_key": "gone.md", "item_ids": ["timeout"]}]
    with pytest.raises(InvalidInputError, match="name"):
        evaluator.create_set("docs", "   ", None, [RESET])


def test_answer_run_scores_answers_and_citations(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(REPLY))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    reset, timeout, quokka = evaluator.results("docs", result["id"])
    assert reset["answer"]["contains_answer"] == 1.0
    assert reset["answer"]["citations"][0]["source_key"] == "errors.md"
    assert timeout["answer"]["contains_answer"] == 0.0
    assert timeout["answer"]["citations"][0]["source_key"] == "timeouts.md"
    assert quokka["answer"]["status"] == "abstained"
    answers = result["aggregates"]["answers"]
    assert answers["contains_answer"] == 0.5 and answers["correct_abstention_rate"] == 1.0
    assert result["snapshot"]["generation"] == {"provider": "fake", "model": "fake-model"}


def test_a_failing_question_is_recorded_and_the_run_continues(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("ETIMEDOUT")))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert result["status"] == "completed" and result["errors"] == 1
    assert evaluator.results("docs", result["id"])[1]["error"]["code"] == "generation_error"
    assert result["aggregates"]["errors"] == 1 and result["aggregates"]["judged"] == 1
    failed = evaluator.results("docs", result["id"], errors_only=True)
    assert [r["item_id"] for r in failed] == ["timeout"]


def test_a_run_where_every_question_fails_is_failed(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("")), items=(RESET, TIMEOUT))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert result["status"] == "failed" and result["error"]["code"] == "generation_error"


def test_cancel_stops_after_the_current_question(prepare: Callable[..., Prepared]) -> None:
    holder: dict[str, Any] = {}

    def respond(messages: Sequence[ChatMessage]) -> str:
        holder["evaluator"].cancel("docs", holder["run"])
        return REPLY

    _, evaluator, set_id = prepare(FakeGenerator(respond))
    holder["evaluator"] = evaluator
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    holder["run"] = started["id"]
    evaluator.execute(started["id"])
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "cancelled" and result["processed"] == 1
    assert result["aggregates"]["partial"] is True and result["aggregates"]["questions"] == 1


def test_deleting_the_collection_stops_a_run(
    prepare: Callable[..., Prepared], caplog: pytest.LogCaptureFixture
) -> None:
    holder: dict[str, Any] = {}

    def respond(messages: Sequence[ChatMessage]) -> str:
        holder["rag"].delete_collection("docs")
        return REPLY

    rag, evaluator, set_id = prepare(FakeGenerator(respond))
    holder["rag"] = rag
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    with caplog.at_level(logging.ERROR, logger="rag_engine.evaluation.live"):
        evaluator.execute(started["id"])
    assert not [r for r in caplog.records if r.name == "rag_engine.evaluation.live"]
    assert rag.store.get_eval_run(started["id"]) is None


def test_one_run_at_a_time_and_answers_need_a_generator(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare()
    with pytest.raises(ConfigurationError):
        evaluator.start("docs", set_id, RunParams(answers=True))
    evaluator.start("docs", set_id, RunParams())
    with pytest.raises(EvaluationBusyError):
        evaluator.start("docs", set_id, RunParams())


def test_recover_marks_unfinished_runs_interrupted(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    started = evaluator.start("docs", set_id, RunParams())
    assert evaluator.recover() == 1
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "interrupted"
    assert result["aggregates"]["partial"] is True and result["aggregates"]["questions"] == 0


def test_results_sort_weakest_first(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    ordered = evaluator.results("docs", result["id"], sort="ndcg@3")
    assert [r["item_id"] for r in ordered] == ["timeout", "reset", "quokka"]
    with pytest.raises(InvalidInputError):
        evaluator.results("docs", result["id"], sort="bogus")


def test_sorting_by_a_metric_the_run_did_not_compute_is_rejected(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    with pytest.raises(InvalidInputError, match="not available in this run; available: .*ndcg@3"):
        evaluator.results("docs", result["id"], sort="ndcg@50")
    with pytest.raises(InvalidInputError, match="contains_answer"):
        evaluator.results("docs", result["id"], sort="contains_answer")  # no answers in this run


def test_a_run_without_results_sorts_by_position_only(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    started = evaluator.start("docs", set_id, RunParams(**SPARSE))  # queued, never executed
    assert evaluator.results("docs", started["id"]) == []
    with pytest.raises(InvalidInputError, match="available: none"):
        evaluator.results("docs", started["id"], sort="ndcg@3")


def test_a_run_whose_questions_all_failed_sorts_by_position_only(
    prepare: Callable[..., Prepared],
) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("")))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert len(evaluator.results("docs", result["id"])) == 3
    with pytest.raises(InvalidInputError, match="available: none"):
        evaluator.results("docs", result["id"], sort="ndcg@3")


@pytest.mark.parametrize(
    "params",
    [{"k_values": [0]}, {"k_values": [5, 5]}, {"k_values": []}, {"temperature": 0.2}, {"x": 1}],
)
def test_run_params_validation(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        RunParams(**params)


def test_k_values_are_sorted() -> None:
    assert RunParams(k_values=[10, 1]).k_values == [1, 10]


def test_failed_questions_sort_last(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare(FakeGenerator(fail_on("ETIMEDOUT")))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    ordered = evaluator.results("docs", result["id"], sort="ndcg@3")
    assert ordered[-1]["item_id"] == "timeout"


def test_an_unexpected_exception_fails_the_run(prepare: Callable[..., Prepared]) -> None:
    def respond(messages: Sequence[ChatMessage]) -> str:
        if "ETIMEDOUT" in messages[-1].content.rsplit("Question: ", 1)[-1]:
            raise ValueError("bug")
        return REPLY

    _, evaluator, set_id = prepare(FakeGenerator(respond))
    result = run(evaluator, set_id, answers=True, **SPARSE)
    assert result["status"] == "failed" and result["error"]["code"] == "internal_error"
    assert result["processed"] == 1


def test_execute_survives_a_failing_store(
    prepare: Callable[..., Prepared],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rag, evaluator, set_id = prepare()

    def boom(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("disk gone")

    started = evaluator.start("docs", set_id, RunParams(**SPARSE))
    monkeypatch.setattr(rag.store, "add_eval_result", boom)
    monkeypatch.setattr(rag.store, "finish_eval_run", boom)
    with caplog.at_level(logging.ERROR, logger="rag_engine.evaluation.live"):
        evaluator.execute(started["id"])  # must not raise
    assert "could not mark evaluation run" in caplog.text
    monkeypatch.undo()
    # the run stays running until recover() marks it interrupted at the next startup
    assert evaluator.require_run("docs", started["id"])["status"] == "running"


def test_recover_keeps_stored_results(prepare: Callable[..., Prepared]) -> None:
    rag, evaluator, set_id = prepare()
    started = evaluator.start("docs", set_id, RunParams())
    assert rag.store.start_eval_run(started["id"], {}, "2026-01-01T00:00:00+00:00")
    stored = {
        "position": 0,
        "item_id": "reset",
        "ranked_documents": [],
        "metrics": None,
        "first_relevant_rank": None,
        "retrieval_latency_ms": 1.0,
        "stage_latency_ms": {},
        "missing_documents": [],
    }
    assert rag.store.add_eval_result(started["id"], 0, "reset", stored, errors=0)
    assert evaluator.recover() == 1
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "interrupted"
    assert result["aggregates"]["questions"] > 0 and result["aggregates"]["partial"] is True


def test_retrieval_depth(prepare: Callable[..., Prepared]) -> None:
    rag, evaluator, _ = prepare()
    candidate_k = rag.settings.retrieval.candidate_k
    assert evaluator._depth(RunParams(k_values=[100])) == min(candidate_k, 200)
    assert evaluator._depth(RunParams(candidate_k=5)) == 5


def test_cancel_on_an_ended_run_conflicts(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    with pytest.raises(ConflictError):
        evaluator.cancel("docs", result["id"])


def test_a_finished_run_has_timestamps(prepare: Callable[..., Prepared]) -> None:
    _, evaluator, set_id = prepare()
    result = run(evaluator, set_id, **SPARSE)
    assert result["started_at"] and result["finished_at"]
    assert result["finished_at"] >= result["started_at"]


def test_a_run_whose_set_vanished_fails(
    prepare: Callable[..., Prepared], monkeypatch: pytest.MonkeyPatch
) -> None:
    rag, evaluator, set_id = prepare()
    started = evaluator.start("docs", set_id, RunParams(**SPARSE))
    monkeypatch.setattr(rag.store, "get_eval_set", lambda *a, **k: None)
    evaluator.execute(started["id"])
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "failed" and result["error"]["code"] == "not_found"


def test_shutdown_interrupts_a_launched_run(prepare: Callable[..., Prepared]) -> None:
    import threading

    answering = threading.Event()
    release = threading.Event()

    def respond(messages: Sequence[ChatMessage]) -> str:
        answering.set()
        release.wait(5)
        return REPLY

    _, evaluator, set_id = prepare(FakeGenerator(respond))
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    evaluator.launch(started["id"])
    assert answering.wait(5)
    stopper = threading.Thread(target=evaluator.shutdown, kwargs={"timeout": 5})
    stopper.start()
    release.set()  # the current question finishes; no further question starts
    stopper.join(10)
    assert not stopper.is_alive()
    result = evaluator.require_run("docs", started["id"])
    assert result["status"] == "interrupted" and result["processed"] == 1
    assert result["aggregates"]["partial"] is True
    with pytest.raises(ConflictError, match="shutting down"):
        evaluator.start("docs", set_id, RunParams(**SPARSE))


def test_shutdown_gives_up_on_a_stuck_run(prepare: Callable[..., Prepared]) -> None:
    import threading
    import time

    release = threading.Event()
    _, evaluator, set_id = prepare(FakeGenerator(lambda _: (release.wait(10), REPLY)[1]))
    started = evaluator.start("docs", set_id, RunParams(answers=True, **SPARSE))
    evaluator.launch(started["id"])
    began = time.perf_counter()
    evaluator.shutdown(timeout=0.2)
    assert time.perf_counter() - began < 2
    release.set()
