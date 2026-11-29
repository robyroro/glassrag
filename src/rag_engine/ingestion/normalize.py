"""Text normalization and assembly of parsed blocks into a :class:`ParsedDocument`."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from rag_engine.core.errors import DocumentRejectedError
from rag_engine.core.models import Metadata, ParsedDocument, Segment, SegmentKind

BLOCK_SEPARATOR = "\n\n"

# C0/C1 control characters except tab and newline, plus BOM and zero-width space. ZWJ/ZWNJ are kept
# because they are meaningful in several scripts.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufeff\u200b]")
_INLINE_SPACE_RE = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_MANY_NEWLINES_RE = re.compile(r"\n{3,}")


class EmptyDocumentError(DocumentRejectedError):
    code = "empty_document"


@dataclass(frozen=True, slots=True)
class Block:
    """A unit of extracted text produced by a parser, before normalization."""

    text: str
    kind: SegmentKind = SegmentKind.PARAGRAPH
    page: int | None = None
    heading_path: tuple[str, ...] = ()
    label: str | None = None


def normalize_text(text: str, *, preserve_whitespace: bool = False) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub("", text)
    if preserve_whitespace:
        lines = [line.rstrip() for line in text.split("\n")]
    else:
        lines = [_INLINE_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = _MANY_NEWLINES_RE.sub("\n\n", text)
    return text.strip("\n") if preserve_whitespace else text.strip()


def assemble(
    blocks: Iterable[Block],
    *,
    title: str | None,
    max_chars: int,
    page_count: int | None = None,
    extracted_metadata: Metadata | None = None,
) -> ParsedDocument:
    parts: list[str] = []
    segments: list[Segment] = []
    offset = 0
    for block in blocks:
        text = normalize_text(block.text, preserve_whitespace=block.kind is SegmentKind.CODE)
        if not text:
            continue
        if parts:
            parts.append(BLOCK_SEPARATOR)
            offset += len(BLOCK_SEPARATOR)
        parts.append(text)
        segments.append(
            Segment(
                start=offset,
                end=offset + len(text),
                kind=block.kind,
                page=block.page,
                heading_path=block.heading_path,
                label=block.label,
            )
        )
        offset += len(text)
        if offset > max_chars:
            raise DocumentRejectedError(
                f"extracted text exceeds the configured limit of {max_chars} characters"
            )
    if not segments:
        raise EmptyDocumentError("the document contains no extractable text")
    clean_title = normalize_text(title) if title else None
    return ParsedDocument(
        text="".join(parts),
        segments=tuple(segments),
        title=clean_title or None,
        page_count=page_count,
        extracted_metadata=extracted_metadata or {},
    )
