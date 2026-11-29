"""rag-engine: a modular, provider-agnostic retrieval and context engineering engine."""

from rag_engine.config import Settings, load_settings
from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import (
    Answer,
    AnswerStatus,
    Citation,
    Document,
    DocumentChunk,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResult,
)
from rag_engine.engine import IngestionSource, QueryEvent, RAGEngine

__version__ = "0.1.0.dev0"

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
