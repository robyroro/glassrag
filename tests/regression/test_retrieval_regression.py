"""Retrieval regression tests on the bundled smoke corpus.

These use only deterministic components (BM25 and the hashing embedder), so rankings are stable
across machines. A failure means a change altered ranking behaviour; update the expectations only
when that change is intended.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import SMOKE_DATASET, make_engine
from rag_engine import RAGEngine
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.datasets import load_beir

DATASET = load_beir(SMOKE_DATASET)


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[RAGEngine, dict[str, str]]]:
    tmp: Path = tmp_path_factory.mktemp("regression")
    with make_engine(tmp) as rag:
        rag.create_collection("smoke")
        rag.ingest_sources(
            "smoke",
            [
                IngestionSource(d.text.encode(), f"{d.id}.txt", source_key=d.id, title=d.title)
                for d in DATASET.corpus
            ],
        )
        mapping = {doc.id: doc.source_key for doc in rag.list_documents("smoke", 1000)}
        yield rag, mapping


def top_document(rag: RAGEngine, mapping: dict[str, str], query: str, mode: str) -> str:
    hits = rag.retrieve(query, "smoke", mode=mode, top_k=3).hits
    return mapping[hits[0].chunk.metadata.document_id]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("ECONNRESET", "tcp-handshake"),
        ("ERR_CONNECTION_RESET", "tcp-handshake"),
        ("PRAGMA journal_mode=WAL", "sqlite-wal"),
        ("RFC 7636", "pkce"),
        ("S256 code_challenge", "pkce"),
        ("AAAA record IPv6", "dns-records"),
        ("429 Retry-After", "http-status"),
        ("port 5432", "default-ports"),
        ("script-src unsafe-inline", "csp"),
    ],
)
def test_exact_identifier_queries_rank_the_right_document_first(
    indexed: tuple[RAGEngine, dict[str, str]], query: str, expected: str
) -> None:
    rag, mapping = indexed
    assert top_document(rag, mapping, query, "sparse") == expected
    assert top_document(rag, mapping, query, "hybrid") == expected


def test_sparse_recall_floor(indexed: tuple[RAGEngine, dict[str, str]]) -> None:
    """Guards against large lexical regressions; the value is a floor, not a benchmark claim."""
    rag, mapping = indexed
    hits = 0
    judged = [q for q in DATASET.queries if q.id in DATASET.qrels]
    for query in judged:
        ranked = [
            mapping[h.chunk.metadata.document_id]
            for h in rag.retrieve(query.text, "smoke", mode="sparse", top_k=5).hits
        ]
        relevant = {d for d, g in DATASET.qrels[query.id].items() if g > 0}
        hits += bool(relevant & set(ranked))
    assert hits / len(judged) >= 0.8
