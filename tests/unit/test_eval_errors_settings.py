"""Error statuses and settings used by live evaluation."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_settings
from rag_engine.api.app import status_for
from rag_engine.core.errors import (
    EvalSetRejectedError,
    EvaluationBusyError,
    PayloadTooLargeError,
)


def test_error_statuses_and_details() -> None:
    problems = [{"line": 2, "message": "question is required"}]
    rejected = EvalSetRejectedError(problems)
    assert status_for(rejected) == 422 and rejected.code == "eval_set_rejected"
    assert rejected.details == problems and "1 problem" in str(rejected)
    assert status_for(EvaluationBusyError()) == 409
    assert EvaluationBusyError().code == "evaluation_busy"
    assert status_for(PayloadTooLargeError("too big")) == 413


def test_evaluation_settings(tmp_path: Path) -> None:
    assert make_settings(tmp_path).evaluation.max_set_items == 1000
    assert make_settings(tmp_path, evaluation={"max_set_items": 5}).evaluation.max_set_items == 5
    with pytest.raises(ValueError, match="max_set_items"):
        make_settings(tmp_path, evaluation={"max_set_items": 0})
