"""The client's public names, and that importing it does not load the engine."""

from __future__ import annotations

import subprocess
import sys

from rag_engine import client


def test_public_names() -> None:
    assert sorted(client.__all__) == client.__all__
    for name in ("Client", "AsyncClient", "ApiError", "StreamError", "QueryStream", "Page"):
        assert name in client.__all__ and hasattr(client, name)


def test_importing_the_client_does_not_load_the_engine() -> None:
    code = (
        "import sys, rag_engine.client;"
        "print('numpy' in sys.modules, 'rag_engine.engine' in sys.modules)"
    )
    result = subprocess.run(  # noqa: S603 - a fixed command with the test's own interpreter
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == ["False", "False"]
