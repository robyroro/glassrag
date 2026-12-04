"""Embedding providers.

* :class:`FastEmbedProvider` – local ONNX inference through FastEmbed. Models are downloaded from
  the Hugging Face Hub on first use and cached under ``<data_dir>/models``. A model fastembed does
  not list can be used from its ONNX export by giving its pooling and dimension (for example
  ``intfloat/multilingual-e5-small``, mean pooling, 384).
* :class:`HashingEmbedder` – deterministic feature hashing of lexical terms. It needs no model
  files and is used for tests and offline smoke runs. It captures term overlap only; it is **not**
  a semantic embedding model and should not be used to judge dense retrieval quality.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

from rag_engine.core.errors import ConfigurationError, DependencyMissingError, EmbeddingError
from rag_engine.core.protocols import FloatArray
from rag_engine.retrieval.lexical import LexicalTokenizer


class HashingEmbedder:
    provider = "hashing"

    def __init__(self, dimension: int = 512) -> None:
        self._dimension = dimension
        self._tokenizer = LexicalTokenizer(split_identifiers=True)

    @property
    def model(self) -> str:
        return f"feature-hashing-{self._dimension}"

    @property
    def dimension(self) -> int:
        return self._dimension

    def _embed(self, text: str) -> FloatArray:
        vector = np.zeros(self._dimension, dtype=np.float32)
        terms = self._tokenizer.tokenize(text)
        features = terms + [f"{a} {b}" for a, b in itertools.pairwise(terms)]
        counts: dict[str, int] = {}
        for feature in features:
            counts[feature] = counts.get(feature, 0) + 1
        for feature, count in counts.items():
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "little")
            sign = 1.0 if value & 1 else -1.0
            vector[(value >> 1) % self._dimension] += sign * (1.0 + math.log(count))
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, self._dimension), dtype=np.float32)
        return np.vstack([self._embed(t) for t in texts])

    def embed_query(self, text: str) -> FloatArray:
        return self._embed(text)


_CUSTOM_LOCK = threading.Lock()


@dataclass(frozen=True)
class CustomModel:
    """How to load a Hub model that fastembed does not list."""

    pooling: str
    dimension: int
    normalize: bool = True
    onnx_file: str = "onnx/model.onnx"


def _register_custom_model(model: str, custom: CustomModel) -> None:
    """Make an unlisted Hub model known to fastembed (once per process)."""
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    with _CUSTOM_LOCK:
        known = {d.get("model") for d in TextEmbedding.list_supported_models()}
        if model in known:
            return
        TextEmbedding.add_custom_model(
            model=model,
            pooling=PoolingType.MEAN if custom.pooling == "mean" else PoolingType.CLS,
            normalization=custom.normalize,
            sources=ModelSource(hf=model),
            dim=custom.dimension,
            model_file=custom.onnx_file,
        )


class FastEmbedProvider:
    provider = "fastembed"

    def __init__(
        self,
        model: str,
        *,
        cache_dir: Path | None = None,
        threads: int | None = None,
        batch_size: int = 32,
        query_prefix: str = "",
        passage_prefix: str = "",
        pooling: str | None = None,
        normalize: bool = True,
        onnx_file: str = "onnx/model.onnx",
        dimension: int | None = None,
    ) -> None:
        try:
            import fastembed  # noqa: F401
        except ImportError as exc:
            raise DependencyMissingError("fastembed", "fastembed") from exc
        if pooling is not None and dimension is None:
            raise ConfigurationError(
                "embedding.dimension is required with embedding.pooling (a custom fastembed model)"
            )
        self._custom = (
            CustomModel(pooling, dimension, normalize, onnx_file)
            if pooling is not None and dimension is not None
            else None
        )
        self._model_name = model
        self._cache_dir = cache_dir
        self._threads = threads
        self._batch_size = batch_size
        self._query_prefix = query_prefix
        self._passage_prefix = passage_prefix
        self._load_lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._model_name

    @cached_property
    def _model(self) -> Any:
        from fastembed import TextEmbedding

        with self._load_lock:
            try:
                if self._custom is not None:
                    _register_custom_model(self._model_name, self._custom)
                return TextEmbedding(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir) if self._cache_dir else None,
                    threads=self._threads,
                )
            except Exception as exc:
                raise EmbeddingError(
                    self.provider, f"could not load model '{self._model_name}': {exc}"
                ) from exc

    @cached_property
    def dimension(self) -> int:
        from fastembed import TextEmbedding

        if self._custom is not None:
            return self._custom.dimension
        for description in TextEmbedding.list_supported_models():
            if description.get("model") == self._model_name and description.get("dim"):
                return int(description["dim"])
        return int(self.embed_query("dimension probe").shape[0])

    def is_cached(self) -> bool:
        """Whether model files appear to be present locally (best-effort, no network access)."""
        if self._cache_dir is None or not self._cache_dir.exists():
            return False
        needle = self._model_name.split("/")[-1].lower()
        return any(needle in p.name.lower() for p in self._cache_dir.iterdir())

    def _run(self, texts: list[str]) -> FloatArray:
        try:
            vectors = list(self._model.embed(texts, batch_size=self._batch_size))
        except EmbeddingError:
            raise
        except Exception as exc:
            raise EmbeddingError(self.provider, f"embedding failed: {exc}") from exc
        return np.asarray(vectors, dtype=np.float32)

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        return self._run([self._passage_prefix + t for t in texts])

    def embed_query(self, text: str) -> FloatArray:
        result: FloatArray = self._run([self._query_prefix + text])[0]
        return result
