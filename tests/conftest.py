"""Pytest configuration and fixtures (helpers live in ``helpers.py``)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import FakeGenerator, make_engine
from rag_engine import RAGEngine


@pytest.fixture(autouse=True)
def hermetic_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings come only from each test: RAG_ENGINE_* variables of the caller are ignored.

    Tests that need a variable set it themselves with ``monkeypatch.setenv``.
    """
    for name in list(os.environ):
        if name.upper().startswith("RAG_ENGINE_"):
            monkeypatch.delenv(name)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    selected = config.getoption("-m") or ""
    for marker in ("models", "ollama", "qdrant_server"):
        if marker in selected:
            continue
        skip = pytest.mark.skip(reason=f"needs '{marker}' (run with -m {marker})")
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[RAGEngine]:
    with make_engine(tmp_path) as rag:
        rag.create_collection("docs")
        yield rag


@pytest.fixture
def fake_generator() -> FakeGenerator:
    return FakeGenerator()
