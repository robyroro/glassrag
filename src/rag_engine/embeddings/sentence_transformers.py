"""Embeddings and cross-encoder reranking with sentence-transformers (PyTorch).

This opens up models that FastEmbed's ONNX runtime does not ship, such as BAAI/bge-m3, multilingual
E5 and the BGE v2 rerankers, on a CPU or a GPU. It needs the ``sentence-transformers`` extra, which
installs PyTorch.

Models download from the Hugging Face Hub on first use into ``<data_dir>/models``. Code shipped
with a model repository runs only when ``trust_remote_code`` is enabled.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

from rag_engine.core.errors import DependencyMissingError, EmbeddingError, RerankerError
from rag_engine.core.protocols import FloatArray

PACKAGE = "sentence-transformers"
EXTRA = "sentence-transformers"


def _require() -> None:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError as exc:
        raise DependencyMissingError(PACKAGE, EXTRA) from exc


class SentenceTransformersEmbedder:
    provider = "sentence_transformers"

    def __init__(
        self,
        model: str,
        *,
        cache_dir: Path | None = None,
        device: str | None = None,
        batch_size: int = 32,
        query_prefix: str = "",
        passage_prefix: str = "",
        trust_remote_code: bool = False,
    ) -> None:
        _require()
        self._model_name = model
        self._cache_dir = cache_dir
        self._device = device
        self._batch_size = batch_size
        self._query_prefix = query_prefix
        self._passage_prefix = passage_prefix
        self._trust_remote_code = trust_remote_code
        self._load_lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._model_name

    @cached_property
    def _model(self) -> Any:
        from sentence_transformers import SentenceTransformer

        with self._load_lock:
            try:
                return SentenceTransformer(
                    self._model_name,
                    device=self._device,
                    cache_folder=str(self._cache_dir) if self._cache_dir else None,
                    trust_remote_code=self._trust_remote_code,
                )
            except Exception as exc:
                raise EmbeddingError(
                    self.provider, f"could not load model '{self._model_name}': {exc}"
                ) from exc

    @cached_property
    def dimension(self) -> int:
        model = self._model
        for name in ("get_embedding_dimension", "get_sentence_embedding_dimension"):
            method = getattr(model, name, None)
            if callable(method):
                value = method()
                if value:
                    return int(value)
        return int(self.embed_query("dimension probe").shape[0])

    def _encode(self, texts: list[str], kind: str) -> FloatArray:
        # encode_query / encode_document apply the model's own prompts when it defines them.
        method = getattr(self._model, f"encode_{kind}", None) or self._model.encode
        try:
            vectors = method(
                texts,
                batch_size=self._batch_size,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            raise EmbeddingError(self.provider, f"embedding failed: {exc}") from exc
        return np.asarray(vectors, dtype=np.float32).reshape(len(texts), -1)

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        return self._encode([self._passage_prefix + t for t in texts], "document")

    def embed_query(self, text: str) -> FloatArray:
        result: FloatArray = self._encode([self._query_prefix + text], "query")[0]
        return result


class SentenceTransformersReranker:
    """Cross-encoder reranking with sentence-transformers' ``CrossEncoder``.

    Scores use the model's default activation (often a sigmoid for single-label rerankers): they
    order passages for one query and are not calibrated probabilities.
    """

    score_kind = "cross_encoder_score"

    def __init__(
        self,
        model: str,
        *,
        cache_dir: Path | None = None,
        device: str | None = None,
        batch_size: int = 16,
        trust_remote_code: bool = False,
    ) -> None:
        _require()
        self._model_name = model
        self._cache_dir = cache_dir
        self._device = device
        self._batch_size = batch_size
        self._trust_remote_code = trust_remote_code
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._model_name

    @cached_property
    def _encoder(self) -> Any:
        from sentence_transformers import CrossEncoder

        with self._lock:
            try:
                return CrossEncoder(
                    self._model_name,
                    device=self._device,
                    cache_folder=str(self._cache_dir) if self._cache_dir else None,
                    trust_remote_code=self._trust_remote_code,
                )
            except Exception as exc:
                raise RerankerError(
                    "sentence_transformers", f"could not load reranker '{self._model_name}': {exc}"
                ) from exc

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        try:
            scores = self._encoder.predict(
                [(query, d) for d in documents],
                batch_size=self._batch_size,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except RerankerError:
            raise
        except Exception as exc:
            raise RerankerError("sentence_transformers", f"reranking failed: {exc}") from exc
        return [float(s) for s in np.asarray(scores).reshape(-1)]
