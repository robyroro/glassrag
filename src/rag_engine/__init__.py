"""rag-engine: a modular, provider-agnostic retrieval and context engineering engine.

Public names are imported lazily (PEP 562), so importing a submodule such as
``rag_engine.ingestion.parsers`` does not load the whole engine. The parser sandbox relies on
this to start its worker process quickly and with little memory.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rag_engine.config import Settings, load_settings
    from rag_engine.core.errors import RagEngineError
    from rag_engine.core.models import (
        Answer,
        AnswerStatus,
        Citation,
        Document,
        DocumentChunk,
        QueryEvent,
        RetrievalMode,
        RetrievalRequest,
        RetrievalResult,
    )
    from rag_engine.engine import IngestionSource, RAGEngine

__version__ = "0.9.0"

_EXPORTS = {
    "Settings": "rag_engine.config",
    "load_settings": "rag_engine.config",
    "RagEngineError": "rag_engine.core.errors",
    "Answer": "rag_engine.core.models",
    "AnswerStatus": "rag_engine.core.models",
    "Citation": "rag_engine.core.models",
    "Document": "rag_engine.core.models",
    "DocumentChunk": "rag_engine.core.models",
    "RetrievalMode": "rag_engine.core.models",
    "RetrievalRequest": "rag_engine.core.models",
    "RetrievalResult": "rag_engine.core.models",
    "IngestionSource": "rag_engine.engine",
    "QueryEvent": "rag_engine.core.models",
    "RAGEngine": "rag_engine.engine",
}

__all__ = [
    "Answer",
    "AnswerStatus",
    "Citation",
    "Document",
    "DocumentChunk",
    "IngestionSource",
    "QueryEvent",
    "RAGEngine",
    "RagEngineError",
    "RetrievalMode",
    "RetrievalRequest",
    "RetrievalResult",
    "Settings",
    "__version__",
    "load_settings",
]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'rag_engine' has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *_EXPORTS])
