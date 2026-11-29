from __future__ import annotations

import pytest

from rag_engine.chunking.builder import build_chunks, index_text
from rag_engine.chunking.strategies import (
    STRATEGIES,
    ChunkSizing,
    StructureChunker,
    build_chunker,
    sentence_spans,
)
from rag_engine.config import IngestionSettings
from rag_engine.core.models import Document, ParsedDocument, utc_now
from rag_engine.core.tokens import RegexTokenCounter
from rag_engine.ingestion.detect import DocumentFormat
from rag_engine.ingestion.normalize import Block, assemble
from rag_engine.ingestion.parsers import parse

COUNTER = RegexTokenCounter()

MARKDOWN = (
    b"# Manual\n\n## Install\n\n"
    + b" ".join(b"Install step %d is described here." % i for i in range(40))
    + b"\n\n## Usage\n\nRun the tool. It prints results.\n\n## Errors\n\n"
    + b" ".join(b"Error E%d means something specific." % i for i in range(30))
)


def parsed_markdown() -> ParsedDocument:
    return parse(MARKDOWN, DocumentFormat.MARKDOWN, IngestionSettings())


def document(parsed: ParsedDocument) -> Document:
    now = utc_now()
    return Document(
        id="doc-1",
        collection="docs",
        source_key="manual.md",
        title=parsed.title or "Manual",
        mime_type="text/markdown",
        fingerprint="f",
        version=1,
        size_bytes=len(MARKDOWN),
        chunk_count=0,
        metadata={"team": "ops"},
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize("strategy", sorted(STRATEGIES))
def test_spans_are_valid_bounded_and_deterministic(strategy: str) -> None:
    parsed = parsed_markdown()
    sizing = ChunkSizing(max_tokens=40, overlap_tokens=8, min_tokens=5)
    chunker = build_chunker(strategy, COUNTER, sizing)
    spans = chunker.split(parsed)
    assert spans == chunker.split(parsed)
    assert len(spans) > 2
    for span in spans:
        assert 0 <= span.start < span.end <= len(parsed.text)
        text = parsed.text[span.start : span.end]
        assert text == text.strip()
        # A folded trailing fragment may exceed the limit by less than min_tokens.
        assert COUNTER.count(text) <= sizing.max_tokens + sizing.min_tokens
    covered = "".join(parsed.text[s.start : s.end] for s in spans)
    for word in ("E29", "step 39", "prints"):
        assert word in covered


def test_fixed_overlap_repeats_tokens() -> None:
    parsed = assemble([Block(" ".join(f"w{i}" for i in range(100)))], title=None, max_chars=10**6)
    spans = build_chunker("fixed", COUNTER, ChunkSizing(30, 10, 0)).split(parsed)
    first, second = (parsed.text[s.start : s.end].split() for s in spans[:2])
    assert first[-10:] == second[:10]


def test_structure_chunks_stay_inside_sections() -> None:
    parsed = parsed_markdown()
    chunker = StructureChunker(COUNTER, ChunkSizing(40, 0, 5))
    for span in chunker.split(parsed):
        text = parsed.text[span.start : span.end]
        assert not ("E0 means" in text and "Install step" in text)
        assert span.section is not None


def test_sentence_spans_respect_abbreviations_and_cjk() -> None:
    text = "Use e.g. this one. Then stop! 你好。再见。"
    sentences = [text[s:e] for s, e in sentence_spans(text, 0, len(text))]
    assert sentences == ["Use e.g. this one.", "Then stop!", "你好。", "再见。"]


def test_chunk_provenance_and_inheritance() -> None:
    pdf_like = assemble(
        [
            Block("Page one text.", page=1),
            Block("Page two text.", page=2),
            Block("Still two.", page=2),
        ],
        title="Report",
        max_chars=10**6,
    )
    doc = document(pdf_like)
    spans = build_chunker("paragraph", COUNTER, ChunkSizing(7, 0, 0)).split(pdf_like)
    chunks = build_chunks(doc, pdf_like, spans, strategy="paragraph", counter=COUNTER)
    assert [(c.metadata.location.page_start, c.metadata.location.page_end) for c in chunks] == [
        (1, 1),
        (2, 2),
    ]
    assert all(c.metadata.user == {"team": "ops"} for c in chunks)
    assert (
        chunks[0].text
        == pdf_like.text[
            chunks[0].metadata.location.char_start : chunks[0].metadata.location.char_end
        ]
    )
    again = build_chunks(doc, pdf_like, spans, strategy="paragraph", counter=COUNTER)
    assert [c.id for c in chunks] == [c.id for c in again]


def test_parent_ids_group_section_chunks() -> None:
    parsed = parsed_markdown()
    spans = StructureChunker(COUNTER, ChunkSizing(30, 0, 5)).split(parsed)
    chunks = build_chunks(document(parsed), parsed, spans, strategy="structure", counter=COUNTER)
    parents: dict[str | None, set[tuple[str, ...]]] = {}
    for chunk in chunks:
        parents.setdefault(chunk.metadata.parent_id, set()).add(
            chunk.metadata.location.heading_path
        )
    assert None not in parents
    assert all(len(paths) == 1 for paths in parents.values())


def test_index_text_adds_context_without_changing_chunk() -> None:
    parsed = parsed_markdown()
    spans = StructureChunker(COUNTER, ChunkSizing(30, 0, 5)).split(parsed)
    chunk = build_chunks(document(parsed), parsed, spans, strategy="structure", counter=COUNTER)[-1]
    assert index_text(chunk, contextual_headers=True).startswith("Manual > Errors\n\n")
    assert index_text(chunk, contextual_headers=False) == chunk.text


def test_invalid_sizing() -> None:
    with pytest.raises(ValueError, match="overlap"):
        ChunkSizing(10, 10, 0)
