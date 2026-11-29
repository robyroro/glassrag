"""Cross-encoder rerankers.

Rerankers are optional. The retrieval pipeline treats any reranker failure as non-fatal: results
keep their fused order and the trace records a warning.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

from rag_engine.core.errors import DependencyMissingError, RerankerError


class FastEmbedReranker:
    """Cross-encoder reranking with FastEmbed (e.g. MS MARCO MiniLM or BGE rerankers).

    Scores are raw model logits: comparable within a query, not across queries, and not
    probabilities.
    """

    score_kind = "cross_encoder_logit"

    def __init__(
        self,
        model: str,
        *,
        cache_dir: Path | None = None,
        threads: int | None = None,
        batch_size: int = 16,
    ) -> None:
        try:
            import fastembed  # noqa: F401
        except ImportError as exc:
            raise DependencyMissingError("fastembed", "fastembed") from exc
        self._model_name = model
        self._cache_dir = cache_dir
        self._threads = threads
        self._batch_size = batch_size
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._model_name

    @cached_property
    def _encoder(self) -> Any:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        with self._lock:
            try:
                return TextCrossEncoder(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir) if self._cache_dir else None,
                    threads=self._threads,
                )
            except Exception as exc:
                raise RerankerError(
                    "fastembed", f"could not load reranker '{self._model_name}': {exc}"
                ) from exc

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        try:
            return [
                float(s)
                for s in self._encoder.rerank(query, list(documents), batch_size=self._batch_size)
            ]
        except RerankerError:
            raise
        except Exception as exc:
            raise RerankerError("fastembed", f"reranking failed: {exc}") from exc
