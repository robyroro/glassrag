"""sentence-transformers embedder and reranker with a fake library (no PyTorch needed)."""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from helpers import make_settings
from rag_engine.config import Settings
from rag_engine.core.errors import DependencyMissingError, EmbeddingError, RerankerError
from rag_engine.embeddings.sentence_transformers import (
    SentenceTransformersEmbedder,
    SentenceTransformersReranker,
)
from rag_engine.factory import build_embedder, build_reranker

CALLS: list[tuple[str, Any]] = []


class FakeSentenceTransformer:
    def __init__(self, name: str, **kwargs: Any) -> None:
        if name == "broken":
            raise OSError("repository not found")
        CALLS.append(("load", {"name": name, **kwargs}))

    def get_sentence_embedding_dimension(self) -> int:
        return 3

    def _vectors(self, texts: list[str]) -> np.ndarray:
        return np.array([[len(t), 1.0, 0.0] for t in texts], dtype=np.float64)

    def encode_query(self, texts: list[str], **kwargs: Any) -> np.ndarray:
        CALLS.append(("query", (texts, kwargs)))
        return self._vectors(texts)

    def encode_document(self, texts: list[str], **kwargs: Any) -> np.ndarray:
        CALLS.append(("document", (texts, kwargs)))
        if "explode" in texts:
            raise RuntimeError("CUDA out of memory")
        return self._vectors(texts)


class FakeCrossEncoder:
    def __init__(self, name: str, **kwargs: Any) -> None:
        CALLS.append(("cross", {"name": name, **kwargs}))

    def predict(self, pairs: list[tuple[str, str]], **kwargs: Any) -> np.ndarray:
        CALLS.append(("predict", (pairs, kwargs)))
        return np.array([len(d) / 10 for _, d in pairs], dtype=np.float32)


@pytest.fixture
def fake_library(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeSentenceTransformer  # type: ignore[attr-defined]
    module.CrossEncoder = FakeCrossEncoder  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    CALLS.clear()
    yield
    CALLS.clear()


def st_settings(tmp_path: Path, **embedding: Any) -> Settings:
    return make_settings(
        tmp_path,
        embedding={"provider": "sentence_transformers", "model": "BAAI/bge-m3", **embedding},
    )


def test_missing_library_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(DependencyMissingError, match=r"rag-engine\[sentence-transformers\]"):
        SentenceTransformersEmbedder("BAAI/bge-m3")
    with pytest.raises(DependencyMissingError):
        SentenceTransformersReranker("BAAI/bge-reranker-v2-m3")


@pytest.mark.usefixtures("fake_library")
def test_embedder_from_settings(tmp_path: Path) -> None:
    embedder = build_embedder(
        st_settings(
            tmp_path,
            device="cpu",
            batch_size=8,
            query_prefix="q: ",
            passage_prefix="p: ",
            trust_remote_code=True,
        )
    )
    assert isinstance(embedder, SentenceTransformersEmbedder)
    assert embedder.provider == "sentence_transformers" and embedder.model == "BAAI/bge-m3"
    assert CALLS == []  # the model loads lazily
    assert embedder.dimension == 3
    load = CALLS[0][1]
    assert load == {
        "name": "BAAI/bge-m3",
        "device": "cpu",
        "cache_folder": str(tmp_path / "data" / "models"),
        "trust_remote_code": True,
    }
    docs = embedder.embed_documents(["ab", "abcd"])
    assert docs.dtype == np.float32 and docs.shape == (2, 3)
    assert CALLS[-1][0] == "document"
    texts, kwargs = CALLS[-1][1]
    assert texts == ["p: ab", "p: abcd"]
    assert kwargs["batch_size"] == 8 and kwargs["show_progress_bar"] is False
    query = embedder.embed_query("x")
    assert query.shape == (3,) and CALLS[-1][1][0] == ["q: x"]
    assert embedder.embed_documents([]).shape == (0, 3)


@pytest.mark.usefixtures("fake_library")
def test_remote_code_is_off_by_default(tmp_path: Path) -> None:
    embedder = build_embedder(st_settings(tmp_path))
    embedder.embed_query("x")
    assert CALLS[0][1]["trust_remote_code"] is False
    assert CALLS[0][1]["device"] is None


@pytest.mark.usefixtures("fake_library")
def test_falls_back_to_encode_without_prompt_methods(monkeypatch: pytest.MonkeyPatch) -> None:
    class OldModel(FakeSentenceTransformer):
        encode_query = None  # type: ignore[assignment]
        encode_document = None  # type: ignore[assignment]

        def encode(self, texts: list[str], **kwargs: Any) -> np.ndarray:
            CALLS.append(("encode", texts))
            return self._vectors(texts)

    monkeypatch.setattr(sys.modules["sentence_transformers"], "SentenceTransformer", OldModel)
    vectors = SentenceTransformersEmbedder("m").embed_documents(["a"])
    assert vectors.shape == (1, 3) and CALLS[-1] == ("encode", ["a"])


@pytest.mark.usefixtures("fake_library")
def test_errors_are_embedding_errors() -> None:
    with pytest.raises(EmbeddingError, match="could not load model 'broken'"):
        _ = SentenceTransformersEmbedder("broken").dimension
    with pytest.raises(EmbeddingError, match="CUDA out of memory"):
        SentenceTransformersEmbedder("m").embed_documents(["explode"])


@pytest.mark.usefixtures("fake_library")
def test_reranker(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        reranking={
            "provider": "sentence_transformers",
            "model": "BAAI/bge-reranker-v2-m3",
            "device": "cuda",
            "batch_size": 4,
        },
    )
    reranker = build_reranker(settings)
    assert isinstance(reranker, SentenceTransformersReranker)
    assert reranker.score_kind == "cross_encoder_score"
    assert reranker.score("q", []) == []
    assert reranker.score("q", ["a", "abc"]) == pytest.approx([0.1, 0.3])
    assert CALLS[0][1]["device"] == "cuda" and CALLS[0][1]["trust_remote_code"] is False
    pairs, kwargs = CALLS[-1][1]
    assert pairs == [("q", "a"), ("q", "abc")] and kwargs["batch_size"] == 4


@pytest.mark.usefixtures("fake_library")
def test_reranker_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise RuntimeError("bad input")

    monkeypatch.setattr(FakeCrossEncoder, "predict", fail)
    with pytest.raises(RerankerError, match="bad input"):
        SentenceTransformersReranker("m").score("q", ["a"])


@pytest.mark.usefixtures("fake_library")
def test_engine_ingests_and_retrieves(tmp_path: Path) -> None:
    from rag_engine import RAGEngine

    with RAGEngine.from_settings(
        st_settings(tmp_path).model_copy(
            update={"vector_store": make_settings(tmp_path).vector_store}
        )
    ) as engine:
        info = engine.create_collection("docs")
        assert (info.embedding_provider, info.dimension) == ("sentence_transformers", 3)
        engine.ingest_bytes("docs", b"Some text about keys.", "a.txt")
        assert engine.retrieve("keys", "docs", mode="dense").hits


@pytest.mark.models
def test_real_model(tmp_path: Path) -> None:  # pragma: no cover - needs PyTorch and a download
    pytest.importorskip("sentence_transformers")
    embedder = SentenceTransformersEmbedder(
        "sentence-transformers/all-MiniLM-L6-v2", cache_dir=tmp_path, device="cpu"
    )
    vectors = embedder.embed_documents(["API keys rotate yearly.", "Cats sleep a lot."])
    query = embedder.embed_query("How often are keys rotated?")
    assert vectors.shape == (2, embedder.dimension) == (2, 384)
    scores = vectors @ query
    assert scores[0] > scores[1]
    reranker = SentenceTransformersReranker(
        "cross-encoder/ms-marco-MiniLM-L6-v2", cache_dir=tmp_path, device="cpu"
    )
    ranked = reranker.score("How often are keys rotated?", ["Cats sleep.", "Keys rotate yearly."])
    assert ranked[1] > ranked[0]


def test_doctor_names_the_missing_extra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    from rag_engine.cli import doctor

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: None if name == "sentence_transformers" else real(name, *a),
    )
    settings = st_settings(tmp_path).model_copy(
        update={
            "reranking": make_settings(
                tmp_path, reranking={"provider": "sentence_transformers"}
            ).reranking
        }
    )
    checks = {c.name: c for c in doctor._model_checks(settings)}
    expected = "sentence_transformers is not installed (extra 'sentence-transformers')"
    assert (checks["embedding model"].status, checks["embedding model"].detail) == (
        "fail",
        expected,
    )
    assert (checks["reranker"].status, checks["reranker"].detail) == ("fail", expected)
