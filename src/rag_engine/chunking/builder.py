"""Turn chunk spans into :class:`DocumentChunk` objects with provenance and inherited metadata."""

from __future__ import annotations

import bisect
from collections.abc import Sequence

from rag_engine.chunking.strategies import ChunkSpan
from rag_engine.core import ids
from rag_engine.core.models import (
    ChunkMetadata,
    Document,
    DocumentChunk,
    ParsedDocument,
    Segment,
    SourceLocation,
)
from rag_engine.core.protocols import TokenCounter


class _SegmentIndex:
    def __init__(self, segments: Sequence[Segment]) -> None:
        self._segments = segments
        self._starts = [s.start for s in segments]

    def overlapping(self, start: int, end: int) -> list[Segment]:
        i = max(0, bisect.bisect_right(self._starts, start) - 1)
        found: list[Segment] = []
        while i < len(self._segments) and self._segments[i].start < end:
            if self._segments[i].end > start:
                found.append(self._segments[i])
            i += 1
        return found


def locate(parsed: ParsedDocument, index: _SegmentIndex, span: ChunkSpan) -> SourceLocation:
    segments = index.overlapping(span.start, span.end)
    pages = [s.page for s in segments if s.page is not None]
    labels = [s.label for s in segments if s.label]
    label: str | None = None
    if labels:
        label = labels[0] if labels[0] == labels[-1] else f"{labels[0]} – {labels[-1]}"
    heading_path = (
        span.section if span.section is not None else (segments[0].heading_path if segments else ())
    )
    return SourceLocation(
        char_start=span.start,
        char_end=span.end,
        page_start=min(pages) if pages else None,
        page_end=max(pages) if pages else None,
        heading_path=heading_path,
        label=label,
    )


def build_chunks(
    document: Document,
    parsed: ParsedDocument,
    spans: Sequence[ChunkSpan],
    *,
    strategy: str,
    counter: TokenCounter,
) -> list[DocumentChunk]:
    index = _SegmentIndex(parsed.segments)
    chunks: list[DocumentChunk] = []
    for ordinal, span in enumerate(spans):
        text = parsed.text[span.start : span.end]
        location = locate(parsed, index, span)
        parent = (
            ids.section_id(document.id, document.version, span.section)
            if span.section is not None
            else None
        )
        metadata = ChunkMetadata(
            document_id=document.id,
            document_title=document.title,
            document_version=document.version,
            source_uri=document.source_uri,
            mime_type=document.mime_type,
            ordinal=ordinal,
            strategy=strategy,
            token_count=counter.count(text),
            location=location,
            parent_id=parent,
            user=dict(document.metadata),
        )
        chunks.append(
            DocumentChunk(
                id=ids.chunk_id(document.id, document.version, ordinal, text),
                collection=document.collection,
                text=text,
                metadata=metadata,
            )
        )
    return chunks


def index_text(chunk: DocumentChunk, *, contextual_headers: bool) -> str:
    """Text that is embedded and lexically indexed for a chunk.

    With contextual headers the document title and heading path are prepended, which helps chunks
    whose text does not repeat the subject they belong to. The stored chunk text, used for
    citations and context, is never modified.
    """
    if not contextual_headers:
        return chunk.text
    header = [chunk.metadata.document_title, *chunk.metadata.location.heading_path]
    unique = [h for i, h in enumerate(header) if h and h not in header[:i]]
    if not unique:
        return chunk.text
    return f"{' > '.join(unique)}\n\n{chunk.text}"
