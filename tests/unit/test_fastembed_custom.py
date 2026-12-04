"""Custom (unlisted) fastembed models: registration from settings, without downloading anything."""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np
import pytest

fastembed = pytest.importorskip("fastembed")

from rag_engine.config import Settings  # noqa: E402
from rag_engine.core.errors import ConfigurationError  # noqa: E402
from rag_engine.embeddings.providers import FastEmbedProvider  # noqa: E402
from rag_engine.factory import build_embedder  # noqa: E402


class FakeTextEmbedding:
    registered: ClassVar[list[dict[str, Any]]] = []
    seen: ClassVar[list[str]] = []

    def __init__(self, model_name: str, **kwargs: Any) -> None:
        self.model_name = model_name

    @classmethod
    def list_supported_models(cls) -> list[dict[str, Any]]:
        return [{"model": r["model"], "dim": r["dim"]} for r in cls.registered]

    @classmethod
    def add_custom_model(cls, **kwargs: Any) -> None:
        cls.registered.append(kwargs)

    def embed(self, texts: list[str], batch_size: int = 32) -> Any:
        self.seen.extend(texts)
        return (np.ones(4, dtype=np.float32) for _ in texts)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeTextEmbedding]:
    FakeTextEmbedding.registered = []
    FakeTextEmbedding.seen = []
    monkeypatch.setattr(fastembed, "TextEmbedding", FakeTextEmbedding)
    return FakeTextEmbedding


def test_custom_model_is_registered_once_and_uses_prefixes(fake: type[FakeTextEmbedding]) -> None:
    settings = Settings.model_validate(
        {
            "embedding": {
                "model": "intfloat/multilingual-e5-small",
                "pooling": "mean",
                "dimension": 384,
                "query_prefix": "query: ",
                "passage_prefix": "passage: ",
            }
        }
    )
    embedder = build_embedder(settings)
    assert embedder.dimension == 384  # known without loading the model
    assert fake.registered == []
    embedder.embed_documents(["Nairobi ni mji mkuu."])
    embedder.embed_query("mji mkuu")
    (registration,) = fake.registered
    assert registration["model"] == "intfloat/multilingual-e5-small"
    assert registration["dim"] == 384 and registration["normalization"] is True
    assert registration["model_file"] == "onnx/model.onnx"
    assert registration["pooling"].name == "MEAN"
    assert fake.seen == ["passage: Nairobi ni mji mkuu.", "query: mji mkuu"]
    # A second provider for the same model does not register it again.
    other = FastEmbedProvider("intfloat/multilingual-e5-small", pooling="cls", dimension=384)
    other.embed_query("x")
    assert len(fake.registered) == 1


def test_custom_model_needs_a_dimension() -> None:
    with pytest.raises(ConfigurationError, match="dimension"):
        FastEmbedProvider("org/unlisted-model", pooling="mean")
