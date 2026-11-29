"""Tests against real local models and services. Skipped unless selected:

pytest -m models     # downloads ~150 MB of ONNX models on first run
pytest -m ollama     # needs `ollama serve` and RAG_ENGINE_TEST_OLLAMA_MODEL (default qwen2.5:3b)
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from helpers import REPO_ROOT, make_settings
from rag_engine import RAGEngine
from rag_engine.core.models import AnswerStatus

MODEL_CACHE = REPO_ROOT / ".rag-engine" / "models"


@pytest.mark.models
def test_fastembed_embeddings_are_semantic() -> None:
    from rag_engine.embeddings.providers import FastEmbedProvider

    embedder = FastEmbedProvider("BAAI/bge-small-en-v1.5", cache_dir=MODEL_CACHE)
    assert embedder.dimension == 384
    docs = embedder.embed_documents(
        ["The cat sat on the mat.", "Quarterly revenue grew by 12 percent."]
    )
    query = embedder.embed_query("Where did the kitten rest?")
    assert docs.shape == (2, 384)
    similarity = docs @ query
    assert similarity[0] > similarity[1]
    assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-3)


@pytest.mark.models
def test_fastembed_reranker_prefers_relevant_passage() -> None:
    from rag_engine.reranking.providers import FastEmbedReranker

    reranker = FastEmbedReranker("Xenova/ms-marco-MiniLM-L-6-v2", cache_dir=MODEL_CACHE)
    scores = reranker.score(
        "How is a TCP connection reset?",
        [
            "Bananas are rich in potassium.",
            "A peer resets a TCP connection by sending an RST segment.",
        ],
    )
    assert scores[1] > scores[0]


@pytest.mark.models
def test_engine_with_local_models(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        embedding={"provider": "fastembed", "cache_dir": str(MODEL_CACHE)},
        vector_store={"provider": "qdrant"},
        reranking={"provider": "fastembed", "cache_dir": str(MODEL_CACHE)},
    )
    with RAGEngine.from_settings(settings) as rag:
        rag.create_collection("docs")
        rag.ingest_path("docs", REPO_ROOT / "examples" / "sample-docs")
        result = rag.retrieve(
            "Which status code means the client is sending requests too quickly?", "docs"
        )
        assert "429" in result.hits[0].chunk.text
        assert [s.name for s in result.trace.stages][-1] == "rerank"


@pytest.mark.ollama
def test_ollama_grounded_answer(tmp_path: Path) -> None:
    model = os.environ.get("RAG_ENGINE_TEST_OLLAMA_MODEL", "qwen2.5:3b")
    settings = make_settings(
        tmp_path, generation={"provider": "ollama", "model": model, "max_tokens": 200}
    )
    with RAGEngine.from_settings(settings) as rag:
        healthy, detail = rag.generator.health() if rag.generator else (False, "no generator")
        if not healthy:
            pytest.skip(detail)
        rag.create_collection("docs")
        rag.ingest_path("docs", REPO_ROOT / "examples" / "sample-docs")
        answer = rag.query("Which port does PostgreSQL use by default?", "docs")
        assert answer.status is AnswerStatus.ANSWERED, answer.text
        assert "5432" in answer.text
        assert not answer.invalid_citation_markers
