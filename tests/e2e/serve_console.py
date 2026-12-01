"""Run the API and the built web console for end-to-end tests.

    uv run python tests/e2e/serve_console.py --port 8765

Offline and deterministic: the hashing embedder, the in-memory vector store and a scripted
generator replace real models, and all data lives in a temporary directory that is removed on
exit. Build the console first (npm --prefix web run build).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS))

import uvicorn  # noqa: E402

from helpers import FakeGenerator, make_engine  # noqa: E402
from rag_engine.api.app import create_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rag-e2e-") as tmp:
        rag = make_engine(Path(tmp), generator=FakeGenerator("The peer reset the connection [1]."))
        try:
            app = create_app(rag.settings, engine=rag)
            uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        finally:
            rag.close()


if __name__ == "__main__":
    main()
