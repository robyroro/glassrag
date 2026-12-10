"""glassrag: a modular, provider-agnostic retrieval and context engineering engine.

Public names are imported lazily (PEP 562), so importing a submodule such as
``glassrag.ingestion.parsers`` does not load the whole engine. The parser sandbox relies on
this to start its worker process quickly and with little memory.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from glassrag.config import Settings, load_settings
    from glassrag.core.errors import RagEngineError
    from glassrag.core.models import (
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
    from glassrag.engine import IngestionSource, RAGEngine

__version__ = "0.10.0"

_EXPORTS = {
    "Settings": "glassrag.config",
    "load_settings": "glassrag.config",
    "RagEngineError": "glassrag.core.errors",
    "Answer": "glassrag.core.models",
    "AnswerStatus": "glassrag.core.models",
    "Citation": "glassrag.core.models",
    "Document": "glassrag.core.models",
    "DocumentChunk": "glassrag.core.models",
    "RetrievalMode": "glassrag.core.models",
    "RetrievalRequest": "glassrag.core.models",
    "RetrievalResult": "glassrag.core.models",
    "IngestionSource": "glassrag.engine",
    "QueryEvent": "glassrag.core.models",
    "RAGEngine": "glassrag.engine",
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
        raise AttributeError(f"module 'glassrag' has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *_EXPORTS])
