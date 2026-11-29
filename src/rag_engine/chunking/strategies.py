"""Chunking strategies.

Every strategy returns character spans over :attr:`ParsedDocument.text` instead of new strings.
Keeping offsets is what makes provenance (pages, headings, character ranges) exact, and it makes
strategies deterministic and cheap to compare in benchmarks.

Sizes are measured with the configured :class:`~rag_engine.core.protocols.TokenCounter`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from rag_engine.core.models import ParsedDocument, Segment, SegmentKind
from rag_engine.core.protocols import TokenCounter


@dataclass(frozen=True, slots=True)
class ChunkSpan:
    start: int
    end: int
    section: tuple[str, ...] | None = None
    """Heading path of the section the chunk was confined to (structure-aware strategy only)."""


class Chunker(Protocol):
    name: str

    def split(self, document: ParsedDocument) -> list[ChunkSpan]: ...


Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class ChunkSizing:
    max_tokens: int
    overlap_tokens: int
    min_tokens: int

    def __post_init__(self) -> None:
        if self.max_tokens < 1 or not 0 <= self.overlap_tokens < self.max_tokens:
            raise ValueError("require max_tokens >= 1 and 0 <= overlap_tokens < max_tokens")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _trim(text: str, start: int, end: int) -> Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if end > start else None


def _token_windows(
    text: str, start: int, end: int, counter: TokenCounter, size: int, overlap: int
) -> list[Span]:
    """Split ``text[start:end]`` into windows of at most ``size`` tokens."""
    tokens = [(start + s, start + e) for s, e in counter.spans(text[start:end])]
    if not tokens:
        return []
    step = size - overlap
    windows: list[Span] = []
    for i in range(0, len(tokens), step):
        window = tokens[i : i + size]
        windows.append((window[0][0], window[-1][1]))
        if i + size >= len(tokens):
            break
    return windows


def _pack(
    text: str, units: Sequence[Span], counter: TokenCounter, sizing: ChunkSizing
) -> list[Span]:
    """Greedily pack atomic units into chunks of at most ``max_tokens`` with unit-level overlap.

    Units must each fit within ``max_tokens``. Overlap repeats whole trailing units of the previous
    chunk whose combined size does not exceed ``overlap_tokens``.
    """
    if not units:
        return []
    sizes = [counter.count(text[s:e]) for s, e in units]
    chunks: list[tuple[int, int]] = []  # (first unit index, last unit index) inclusive
    first = 0
    total = 0
    i = 0
    while i < len(units):
        if total + sizes[i] <= sizing.max_tokens or i == first:
            total += sizes[i]
            i += 1
            continue
        chunks.append((first, i - 1))
        # Walk back from the end of the emitted chunk to collect overlap units, always leaving
        # at least one new unit so the loop makes progress.
        new_first = i
        overlap = 0
        j = i - 1
        while j > first and overlap + sizes[j] <= sizing.overlap_tokens:
            overlap += sizes[j]
            new_first = j
            j -= 1
        # Shrink the overlap if it would not leave room for the next unit.
        while new_first < i and sum(sizes[new_first:i]) + sizes[i] > sizing.max_tokens:
            new_first += 1
        first = new_first
        total = sum(sizes[first:i])
    chunks.append((first, len(units) - 1))

    # Fold a too-small trailing chunk into its predecessor instead of emitting a fragment.
    if len(chunks) > 1:
        last_first, last_end = chunks[-1]
        prev_first, prev_end = chunks[-2]
        tail = sum(sizes[max(last_first, prev_end + 1) : last_end + 1])
        if tail < sizing.min_tokens:
            chunks[-2:] = [(prev_first, last_end)]
    return [(units[a][0], units[b][1]) for a, b in chunks]


_SENTENCE_END = re.compile(
    r"[.!?]+[\"'\u201d\u2019)\]]*(?=\s|$)|[\u3002\uff01\uff1f]+[\"'\u201d\u2019)\]]*|\n\s*\n"
)


def sentence_spans(text: str, start: int, end: int) -> list[Span]:
    """Heuristic sentence segmentation.

    A boundary is terminal punctuation followed by whitespace, unless the next word starts with a
    lowercase letter (which catches most abbreviations such as "e.g. this"), or a blank line.
    """
    spans: list[Span] = []
    cursor = start
    for match in _SENTENCE_END.finditer(text, start, end):
        boundary = match.end()
        following = text[boundary:end].lstrip()[:1]
        if match.group().strip() and following.islower():
            continue
        trimmed = _trim(text, cursor, boundary)
        if trimmed:
            spans.append(trimmed)
        cursor = boundary
    trimmed = _trim(text, cursor, end)
    if trimmed:
        spans.append(trimmed)
    return spans


def _fit(
    text: str, spans: Sequence[Span], counter: TokenCounter, sizing: ChunkSizing, *, sentences: bool
) -> list[Span]:
    """Break any span larger than ``max_tokens``: first by sentences, then by token windows."""
    result: list[Span] = []
    for start, end in spans:
        if counter.count(text[start:end]) <= sizing.max_tokens:
            result.append((start, end))
            continue
        parts = sentence_spans(text, start, end) if sentences else [(start, end)]
        if len(parts) <= 1:
            result.extend(_token_windows(text, start, end, counter, sizing.max_tokens, 0))
        else:
            result.extend(_fit(text, parts, counter, sizing, sentences=False))
    return result


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


class FixedTokenChunker:
    """Fixed-size token windows with token overlap. Ignores document structure entirely."""

    name = "fixed"

    def __init__(self, counter: TokenCounter, sizing: ChunkSizing) -> None:
        self._counter = counter
        self._sizing = sizing

    def split(self, document: ParsedDocument) -> list[ChunkSpan]:
        text = document.text
        windows = _token_windows(
            text, 0, len(text), self._counter, self._sizing.max_tokens, self._sizing.overlap_tokens
        )
        if len(windows) > 1:
            tail_tokens = self._counter.count(text[windows[-1][0] : windows[-1][1]])
            new_tokens = tail_tokens - self._sizing.overlap_tokens
            if new_tokens < self._sizing.min_tokens:
                windows[-2:] = [(windows[-2][0], windows[-1][1])]
        return [ChunkSpan(s, e) for s, e in windows]


class RecursiveChunker:
    """Split on progressively finer separators until pieces fit, then pack pieces greedily."""

    name = "recursive"
    _SEPARATORS: tuple[re.Pattern[str], ...] = (
        re.compile(r"\n\s*\n"),
        re.compile(r"\n"),
        re.compile(r"(?<=[.!?\u3002\uff01\uff1f])\s+"),
        re.compile(r"[;:,]\s+"),
        re.compile(r"\s+"),
    )

    def __init__(self, counter: TokenCounter, sizing: ChunkSizing) -> None:
        self._counter = counter
        self._sizing = sizing

    def split(self, document: ParsedDocument) -> list[ChunkSpan]:
        text = document.text
        pieces = self._split(text, 0, len(text), 0)
        return [ChunkSpan(s, e) for s, e in _pack(text, pieces, self._counter, self._sizing)]

    def _split(self, text: str, start: int, end: int, level: int) -> list[Span]:
        trimmed = _trim(text, start, end)
        if trimmed is None:
            return []
        start, end = trimmed
        if self._counter.count(text[start:end]) <= self._sizing.max_tokens:
            return [(start, end)]
        if level >= len(self._SEPARATORS):
            return _token_windows(text, start, end, self._counter, self._sizing.max_tokens, 0)
        pieces: list[Span] = []
        cursor = start
        for match in self._SEPARATORS[level].finditer(text, start, end):
            # Separators stay attached to the preceding piece so offsets remain contiguous.
            pieces.extend(self._split(text, cursor, match.end(), level + 1))
            cursor = match.end()
        pieces.extend(self._split(text, cursor, end, level + 1))
        return pieces


class SentenceChunker:
    """Pack whole sentences; overlap repeats trailing sentences."""

    name = "sentence"

    def __init__(self, counter: TokenCounter, sizing: ChunkSizing) -> None:
        self._counter = counter
        self._sizing = sizing

    def split(self, document: ParsedDocument) -> list[ChunkSpan]:
        text = document.text
        units = _fit(
            text, sentence_spans(text, 0, len(text)), self._counter, self._sizing, sentences=False
        )
        return [ChunkSpan(s, e) for s, e in _pack(text, units, self._counter, self._sizing)]


class ParagraphChunker:
    """Pack whole parser blocks (paragraphs, rows, records); oversized blocks split by sentence."""

    name = "paragraph"

    def __init__(self, counter: TokenCounter, sizing: ChunkSizing) -> None:
        self._counter = counter
        self._sizing = sizing

    def split(self, document: ParsedDocument) -> list[ChunkSpan]:
        text = document.text
        units = _fit(
            text,
            [(s.start, s.end) for s in document.segments],
            self._counter,
            self._sizing,
            sentences=True,
        )
        return [ChunkSpan(s, e) for s, e in _pack(text, units, self._counter, self._sizing)]


class StructureChunker:
    """Never let a chunk cross a section boundary; pack blocks within each section.

    Sections are runs of segments that share a heading path. Sections smaller than ``min_tokens``
    (typically a heading immediately followed by a sub-heading) are merged into the next section.
    """

    name = "structure"

    def __init__(self, counter: TokenCounter, sizing: ChunkSizing) -> None:
        self._counter = counter
        self._sizing = sizing

    def split(self, document: ParsedDocument) -> list[ChunkSpan]:
        text = document.text
        result: list[ChunkSpan] = []
        for path, segments in self._sections(document):
            units = _fit(
                text,
                [(s.start, s.end) for s in segments],
                self._counter,
                self._sizing,
                sentences=True,
            )
            for start, end in _pack(text, units, self._counter, self._sizing):
                result.append(ChunkSpan(start, end, section=path))
        return result

    def _sections(self, document: ParsedDocument) -> list[tuple[tuple[str, ...], list[Segment]]]:
        sections: list[tuple[tuple[str, ...], list[Segment]]] = []
        for segment in document.segments:
            if sections and (
                segment.heading_path == sections[-1][0] and segment.kind is not SegmentKind.HEADING
            ):
                sections[-1][1].append(segment)
            else:
                sections.append((segment.heading_path, [segment]))
        merged: list[tuple[tuple[str, ...], list[Segment]]] = []
        pending: list[Segment] = []
        for path, section in sections:
            combined = pending + section
            pending = []
            size = self._counter.count(document.text[combined[0].start : combined[-1].end])
            if size < self._sizing.min_tokens:
                pending = combined
                continue
            merged.append((path, combined))
        if pending:
            if merged:
                merged[-1][1].extend(pending)
            else:
                merged.append((pending[-1].heading_path, pending))
        return merged


STRATEGIES: dict[
    str,
    type[
        FixedTokenChunker | RecursiveChunker | SentenceChunker | ParagraphChunker | StructureChunker
    ],
] = {
    "fixed": FixedTokenChunker,
    "recursive": RecursiveChunker,
    "sentence": SentenceChunker,
    "paragraph": ParagraphChunker,
    "structure": StructureChunker,
}


def build_chunker(strategy: str, counter: TokenCounter, sizing: ChunkSizing) -> Chunker:
    try:
        cls = STRATEGIES[strategy]
    except KeyError:
        raise ValueError(f"unknown chunking strategy '{strategy}'") from None
    return cls(counter, sizing)
