"""Format detection from content and file name.

Detection trusts magic bytes over extensions: a file named ``report.pdf`` that is not a PDF is
rejected rather than handed to a parser for a different format.
"""

from __future__ import annotations

import io
import json
import zipfile
from enum import StrEnum
from pathlib import PurePath

from rag_engine.core.errors import DocumentRejectedError, UnsupportedFormatError


class DocumentFormat(StrEnum):
    PDF = "application/pdf"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    MARKDOWN = "text/markdown"
    HTML = "text/html"
    TEXT = "text/plain"
    CSV = "text/csv"
    JSON = "application/json"
    JSONL = "application/x-ndjson"


_EXTENSIONS: dict[str, DocumentFormat] = {
    ".pdf": DocumentFormat.PDF,
    ".docx": DocumentFormat.DOCX,
    ".md": DocumentFormat.MARKDOWN,
    ".markdown": DocumentFormat.MARKDOWN,
    ".html": DocumentFormat.HTML,
    ".htm": DocumentFormat.HTML,
    ".xhtml": DocumentFormat.HTML,
    ".txt": DocumentFormat.TEXT,
    ".text": DocumentFormat.TEXT,
    ".rst": DocumentFormat.TEXT,
    ".log": DocumentFormat.TEXT,
    ".csv": DocumentFormat.CSV,
    ".tsv": DocumentFormat.CSV,
    ".json": DocumentFormat.JSON,
    ".jsonl": DocumentFormat.JSONL,
    ".ndjson": DocumentFormat.JSONL,
}

_MIME_HINTS: dict[str, DocumentFormat] = {fmt.value: fmt for fmt in DocumentFormat} | {
    "text/x-markdown": DocumentFormat.MARKDOWN,
    "application/xhtml+xml": DocumentFormat.HTML,
    "text/tab-separated-values": DocumentFormat.CSV,
    "application/jsonl": DocumentFormat.JSONL,
}

_BINARY_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG", "PNG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"\x1f\x8b", "gzip archive"),
    (b"7z\xbc\xaf\x27\x1c", "7z archive"),
    (b"Rar!\x1a\x07", "RAR archive"),
    (b"\x7fELF", "ELF executable"),
    (b"\xd0\xcf\x11\xe0", "legacy Office (OLE) document"),
)

SUPPORTED_EXTENSIONS = frozenset(_EXTENSIONS)


def detect_format(
    data: bytes, filename: str | None = None, mime_hint: str | None = None
) -> DocumentFormat:
    ext = PurePath(filename).suffix.lower() if filename else ""
    by_ext = _EXTENSIONS.get(ext)

    if data.startswith(b"%PDF-"):
        return DocumentFormat.PDF
    if data.startswith(b"PK\x03\x04"):
        if _is_docx(data):
            return DocumentFormat.DOCX
        raise UnsupportedFormatError("ZIP archives other than .docx are not supported")
    for signature, label in _BINARY_SIGNATURES:
        if data.startswith(signature):
            raise UnsupportedFormatError(f"unsupported binary content ({label})")
    if _is_pe_executable(data):
        raise UnsupportedFormatError("unsupported binary content (Windows executable)")

    if by_ext in (DocumentFormat.PDF, DocumentFormat.DOCX):
        raise DocumentRejectedError(f"content does not match the '{ext}' extension")
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise UnsupportedFormatError("binary content is not supported")

    if by_ext is not None:
        return by_ext
    if ext:
        raise UnsupportedFormatError(f"unsupported file extension '{ext}'")
    if mime_hint:
        hinted = _MIME_HINTS.get(mime_hint.split(";")[0].strip().lower())
        if hinted is not None and hinted not in (DocumentFormat.PDF, DocumentFormat.DOCX):
            return hinted
    return _sniff_text(data)


def _is_pe_executable(data: bytes) -> bool:
    """A real PE file: an ``MZ`` DOS header whose ``e_lfanew`` (uint32 at 0x3C) points at the
    ``PE`` signature followed by two NUL bytes.

    Two bytes of ``MZ`` alone are not enough: ordinary text can start with them. A DOS-only
    executable without a PE header still contains NUL bytes and is rejected as binary later.
    """
    if not data.startswith(b"MZ") or len(data) < 64:
        return False
    offset = int.from_bytes(data[0x3C:0x40], "little")
    return data[offset : offset + 4] == b"PE\x00\x00"


def _is_docx(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile as exc:
        raise DocumentRejectedError("corrupted ZIP container") from exc


def _sniff_text(data: bytes) -> DocumentFormat:
    head = data[:2048].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")):
        return DocumentFormat.HTML
    if head[:1] in (b"{", b"["):
        try:
            json.loads(data)
        except (ValueError, RecursionError):
            return DocumentFormat.TEXT
        return DocumentFormat.JSON
    return DocumentFormat.TEXT
