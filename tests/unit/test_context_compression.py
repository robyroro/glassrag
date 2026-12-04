from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from rag_engine.config import ContextSettings
from rag_engine.context.assembler import GAP, ContextAssembler
from rag_engine.core.errors import ConfigurationError
from rag_engine.core.models import ChunkMetadata, DocumentChunk, RetrievedChunk, SourceLocation
from rag_engine.core.tokens import RegexTokenCounter
from rag_engine.grounding.citations import select_excerpt

COUNTER = RegexTokenCounter()
QUERY = "why do glaciers retreat in warm summers"


def hit(rank: int, text: str, doc: str = "d1") -> RetrievedChunk:
    meta = ChunkMetadata(
        document_id=doc,
        document_title=f"Title {doc}",
        document_version=1,
        mime_type="text/plain",
        ordinal=rank,
        strategy="recursive",
        token_count=COUNTER.count(text),
        location=SourceLocation(char_start=rank * 1000, char_end=rank * 1000 + len(text)),
    )
    chunk = DocumentChunk(id=f"c{rank}", collection="docs", text=text, metadata=meta)
    return RetrievedChunk(chunk=chunk, rank=rank, score=1.0 / rank, score_kind="rrf")


def assembler(embedder: object = None, **kwargs: object) -> ContextAssembler:
    settings = ContextSettings(compression="extractive", **kwargs)  # type: ignore[arg-type]
    return ContextAssembler(COUNTER, settings, embedder=embedder)  # type: ignore[arg-type]


HITS = [
    hit(
        1,
        "Glaciers retreat when summers get warm. The museum opens at nine every day. "
        "Warm summers melt glaciers faster than winters rebuild them.",
    ),
    hit(2, "Pasta should be boiled in salted water. Bees visit flowers in spring.", doc="d2"),
    hit(3, "Mountain glaciers retreat as summer temperatures rise.", doc="d3"),
]


def test_keeps_relevant_sentences_of_several_chunks_within_the_budget() -> None:
    ctx = assembler(max_chunks_per_document=None).assemble(HITS, query=QUERY, budget_tokens=26)
    assert ctx.token_count <= 26
    assert [item.chunk.id for item in ctx.items] == ["c1", "c3"]
    first = ctx.items[0]
    assert "museum" not in first.text and first.truncated
    assert first.text == (
        "Glaciers retreat when summers get warm." + GAP
        + "Warm summers melt glaciers faster than winters rebuild them."
    )  # fmt: skip
    assert len(first.spans) == 2
    assert GAP.join(first.chunk.text[s:e] for s, e in first.spans) == first.text
    assert first.token_count == COUNTER.count(first.text)
    assert not ctx.items[1].truncated
    assert ctx.items[1].spans == ((0, len(HITS[2].chunk.text)),)
    assert {d.chunk_id: d.reason for d in ctx.dropped} == {"c2": "budget"}
    assert sum(item.token_count for item in ctx.items) == ctx.token_count


def test_adjacent_sentences_stay_contiguous() -> None:
    ctx = assembler(budget_tokens=400).assemble(HITS, query=QUERY)
    first = ctx.items[0]
    assert first.text == HITS[0].chunk.text and not first.truncated
    assert first.spans == ((0, len(HITS[0].chunk.text)),)


def test_rank_weight_one_follows_retrieval_order() -> None:
    ctx = assembler(compression_rank_weight=1.0).assemble(HITS, query=QUERY, budget_tokens=12)
    assert [item.chunk.id for item in ctx.items] == ["c1"]
    assert ctx.items[0].text.startswith("Glaciers retreat")


def test_without_a_query_whole_chunks_are_used() -> None:
    ctx = assembler(budget_tokens=400).assemble(HITS)
    assert [item.text for item in ctx.items] == [h.chunk.text for h in HITS]
    assert all(item.spans == ((0, len(item.text)),) for item in ctx.items)


def test_filters_still_apply_before_compression() -> None:
    hits = [*HITS, hit(4, HITS[0].chunk.text, doc="d4"), hit(5, "Glaciers retreat.", doc="d1")]
    ctx = assembler(budget_tokens=400, max_chunks_per_document=1).assemble(hits, query=QUERY)
    reasons = {d.chunk_id: d.reason for d in ctx.dropped}
    assert reasons == {"c4": "duplicate", "c5": "document_cap"}


class BagOfWords:
    provider = "test"
    model = "bag"
    dimension = 64

    def __init__(self) -> None:
        self.embedded: list[str] = []

    def _vector(self, text: str) -> np.ndarray:
        vector = np.zeros(self.dimension, dtype=np.float32)
        for word in text.lower().replace(".", " ").split():
            vector[hash(word.rstrip("s")) % self.dimension] += 1
        return vector

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        self.embedded.extend(texts)
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._vector(text)


def test_dense_scorer_needs_an_embedder_and_caches_sentences() -> None:
    with pytest.raises(ConfigurationError, match="needs an embedding model"):
        assembler(compression_scorer="dense")
    embedder = BagOfWords()
    dense = assembler(embedder, compression_scorer="dense")
    ctx = dense.assemble(HITS, query=QUERY, budget_tokens=12)
    assert ctx.items and "glacier" in ctx.items[0].text.lower()
    assert "museum" not in " ".join(item.text for item in ctx.items)
    first_pass = len(embedder.embedded)
    dense.assemble(HITS, query="pasta in salted water", budget_tokens=12)
    assert len(embedder.embedded) == first_pass  # every sentence was cached


def test_excerpt_of_a_compressed_item_stays_in_one_piece() -> None:
    ctx = assembler(max_chunks_per_document=None).assemble(HITS, query=QUERY, budget_tokens=26)
    item = ctx.items[0]
    excerpt = select_excerpt(item, "warm summers melt glaciers")
    assert GAP not in excerpt and excerpt in item.chunk.text
    assert excerpt.startswith("Warm summers melt glaciers")
