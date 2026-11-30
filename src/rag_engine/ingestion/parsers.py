"""Format-specific text extraction.

Parsers receive untrusted bytes. Each one enforces the configured limits before doing work that
scales with input size, and converts library-specific failures into :class:`DocumentRejectedError`
so a malformed file fails its own ingestion item without affecting others.

By default the engine calls :func:`parse` inside a worker process with time and memory limits
(:mod:`rag_engine.ingestion.sandbox`); these functions themselves are plain in-process code.
"""

from __future__ import annotations

import codecs
import csv
import io
import json
import re
import zipfile
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from typing import Any

from rag_engine.config import IngestionSettings
from rag_engine.core.errors import DocumentRejectedError
from rag_engine.core.models import Metadata, ParsedDocument, SegmentKind
from rag_engine.ingestion.detect import DocumentFormat
from rag_engine.ingestion.normalize import Block, assemble

Parser = Callable[[bytes, IngestionSettings], ParsedDocument]


def parse(data: bytes, fmt: DocumentFormat, limits: IngestionSettings) -> ParsedDocument:
    if len(data) > limits.max_file_bytes:
        raise DocumentRejectedError(
            f"file size {len(data)} bytes exceeds the limit of {limits.max_file_bytes} bytes"
        )
    return _PARSERS[fmt](data, limits)


# ---------------------------------------------------------------------------
# Text decoding
# ---------------------------------------------------------------------------


def decode_text(data: bytes) -> tuple[str, str]:
    """Decode bytes as text, returning ``(text, encoding)``.

    BOMs are honoured, then strict UTF-8 is attempted. Windows-1252 and finally Latin-1 (which
    cannot fail) are used as fallbacks; the encoding used is recorded in document metadata.
    """
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            try:
                return data.decode(encoding), encoding
            except UnicodeDecodeError as exc:
                raise DocumentRejectedError(f"invalid {encoding} text") from exc
    for encoding in ("utf-8", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def _paragraph_blocks(text: str, **block_kwargs: Any) -> Iterator[Block]:
    for paragraph in re.split(r"\n\s*\n", text):
        if paragraph.strip():
            yield Block(paragraph, **block_kwargs)


# ---------------------------------------------------------------------------
# Plain text and Markdown
# ---------------------------------------------------------------------------


def parse_text(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    return assemble(
        _paragraph_blocks(text),
        title=None,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding},
    )


_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def parse_markdown(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    title: str | None = None

    # YAML front matter: only a 'title' key is interpreted; the block is not indexed.
    if lines and lines[0].strip() == "---":
        for end in range(1, min(len(lines), 200)):
            if lines[end].strip() in ("---", "..."):
                for line in lines[1:end]:
                    key, _, value = line.partition(":")
                    if key.strip().lower() == "title" and value.strip():
                        title = value.strip().strip("\"'")
                lines = lines[end + 1 :]
                break

    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    paragraph: list[str] = []
    code: list[str] | None = None
    fence = ""

    def path() -> tuple[str, ...]:
        return tuple(h for _, h in headings)

    def flush() -> None:
        if paragraph:
            blocks.append(Block("\n".join(paragraph), heading_path=path()))
            paragraph.clear()

    def open_heading(level: int, heading: str) -> None:
        nonlocal title
        while headings and headings[-1][0] >= level:
            headings.pop()
        headings.append((level, heading))
        if title is None and level == 1:
            title = heading
        blocks.append(Block(heading, kind=SegmentKind.HEADING, heading_path=path()))

    for line in lines:
        if code is not None:
            if line.strip().startswith(fence):
                blocks.append(Block("\n".join(code), kind=SegmentKind.CODE, heading_path=path()))
                code = None
            else:
                code.append(line)
            continue
        fence_match = _FENCE.match(line)
        if fence_match:
            flush()
            fence = fence_match.group(1)[:3]
            code = []
            continue
        heading_match = _ATX_HEADING.match(line)
        if heading_match:
            flush()
            open_heading(len(heading_match.group(1)), heading_match.group(2).strip())
            continue
        underline = _SETEXT_UNDERLINE.match(line)
        if underline and len(paragraph) == 1 and paragraph[0].strip():
            heading = paragraph.pop().strip()
            open_heading(1 if underline.group(1)[0] == "=" else 2, heading)
            continue
        if not line.strip():
            flush()
        else:
            paragraph.append(line)
    flush()
    if code:  # unterminated fence: keep the content rather than dropping it
        blocks.append(Block("\n".join(code), kind=SegmentKind.CODE, heading_path=path()))

    return assemble(
        blocks,
        title=title,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding},
    )


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_SKIP_TAGS = frozenset(
    {"script", "style", "noscript", "template", "svg", "iframe", "object", "head"}
)
_BLOCK_TAGS = frozenset(
    {
        "p", "div", "section", "article", "main", "header", "footer", "nav", "aside", "li", "ul",
        "ol", "dl", "dt", "dd", "blockquote", "figure", "figcaption", "table", "thead", "tbody",
        "tr", "form", "fieldset", "address", "details", "summary", "br", "hr",
    }
)  # fmt: skip
_HEADING_TAGS = {f"h{i}": i for i in range(1, 7)}
_VOID_TAGS = frozenset(
    {
        "br",
        "hr",
        "img",
        "input",
        "meta",
        "link",
        "area",
        "base",
        "col",
        "embed",
        "source",
        "track",
        "wbr",
    }
)


class _HTMLExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self.title: str | None = None
        self._buffer: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._heading_level: int | None = None
        self._headings: list[tuple[int, str]] = []
        self._pre_depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _path(self) -> tuple[str, ...]:
        return tuple(h for _, h in self._headings)

    def _flush(self) -> None:
        text = "".join(self._buffer)
        self._buffer.clear()
        if not text.strip():
            return
        kind = SegmentKind.CODE if self._pre_depth else SegmentKind.PARAGRAPH
        self.blocks.append(Block(text, kind=kind, heading_path=self._path()))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
            return
        if tag in _SKIP_TAGS:
            if tag not in _VOID_TAGS:
                self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS:
            self._flush()
            self._heading_level = _HEADING_TAGS[tag]
        elif tag == "pre":
            self._flush()
            self._pre_depth += 1
        elif tag == "tr":
            self._flush()
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            self.title = "".join(self._title_parts).strip() or None
            return
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS and self._heading_level is not None:
            heading = " ".join("".join(self._buffer).split())
            self._buffer.clear()
            level = self._heading_level
            self._heading_level = None
            if heading:
                while self._headings and self._headings[-1][0] >= level:
                    self._headings.pop()
                self._headings.append((level, heading))
                self.blocks.append(
                    Block(heading, kind=SegmentKind.HEADING, heading_path=self._path())
                )
        elif tag == "pre":
            self._flush()
            self._pre_depth = max(0, self._pre_depth - 1)
        elif tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            cells = [c for c in self._row if c]
            if cells:
                self.blocks.append(
                    Block(" | ".join(cells), kind=SegmentKind.TABLE_ROW, heading_path=self._path())
                )
            self._row = None
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._skip_depth:
            return
        elif self._cell is not None:
            self._cell.append(data)
        else:
            self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def parse_html(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    extractor = _HTMLExtractor()
    try:
        extractor.feed(text)
        extractor.close()
    except (AssertionError, ValueError) as exc:  # HTMLParser signals hard failures this way
        raise DocumentRejectedError(f"malformed HTML: {exc}") from exc
    title = extractor.title
    if title is None:
        title = next((b.text for b in extractor.blocks if b.kind is SegmentKind.HEADING), None)
    return assemble(
        extractor.blocks,
        title=title,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding},
    )


# ---------------------------------------------------------------------------
# CSV, JSON, JSON Lines
# ---------------------------------------------------------------------------


def parse_csv(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    sample = text[:16384]
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    blocks: list[Block] = []
    try:
        header = next(reader, None)
        if header is None:
            return assemble([], title=None, max_chars=limits.max_extracted_chars)
        columns = [h.strip() or f"column_{i + 1}" for i, h in enumerate(header)]
        for row_number, row in enumerate(reader, start=1):
            if row_number > limits.max_csv_rows:
                raise DocumentRejectedError(f"CSV exceeds the limit of {limits.max_csv_rows} rows")
            fields = [
                f"{columns[i] if i < len(columns) else f'column_{i + 1}'}: {value.strip()}"
                for i, value in enumerate(row)
                if value.strip()
            ]
            if fields:
                blocks.append(
                    Block(" | ".join(fields), kind=SegmentKind.TABLE_ROW, label=f"row {row_number}")
                )
    except csv.Error as exc:
        raise DocumentRejectedError(f"malformed CSV: {exc}") from exc
    return assemble(
        blocks,
        title=None,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding, "columns": ", ".join(columns)[:500]},
    )


def _check_depth(value: Any, max_depth: int) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > max_depth:
            raise DocumentRejectedError(f"JSON nesting exceeds the limit of {max_depth} levels")
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)


def _flatten(value: Any, prefix: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _flatten(item, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _flatten(item, f"{prefix}[{index}]")
    elif value is None:
        return
    else:
        rendered = value if isinstance(value, str) else json.dumps(value)
        yield f"{prefix}: {rendered}" if prefix else str(rendered)


def _load_json(text: str, max_depth: int) -> Any:
    try:
        value = json.loads(text)
    except RecursionError as exc:
        raise DocumentRejectedError("JSON nesting is too deep") from exc
    except ValueError as exc:
        raise DocumentRejectedError(f"malformed JSON: {exc}") from exc
    _check_depth(value, max_depth)
    return value


def _record_block(value: Any, label: str) -> Block:
    return Block("\n".join(_flatten(value)), kind=SegmentKind.RECORD, label=label)


def parse_json(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    value = _load_json(text, limits.max_json_depth)
    title: str | None = None
    if isinstance(value, list):
        blocks = [_record_block(item, f"[{i}]") for i, item in enumerate(value)]
    elif isinstance(value, dict):
        raw_title = value.get("title")
        title = raw_title if isinstance(raw_title, str) else None
        blocks = [_record_block({key: item}, str(key)) for key, item in value.items()]
    else:
        blocks = [_record_block(value, "value")]
    return assemble(
        blocks,
        title=title,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding},
    )


def parse_jsonl(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    text, encoding = decode_text(data)
    blocks: list[Block] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if len(blocks) >= limits.max_csv_rows:
            raise DocumentRejectedError(f"JSON Lines input exceeds {limits.max_csv_rows} records")
        try:
            value = _load_json(line, limits.max_json_depth)
        except DocumentRejectedError as exc:
            raise DocumentRejectedError(f"line {line_number}: {exc}") from exc
        blocks.append(_record_block(value, f"line {line_number}"))
    return assemble(
        blocks,
        title=None,
        max_chars=limits.max_extracted_chars,
        extracted_metadata={"encoding": encoding},
    )


# ---------------------------------------------------------------------------
# PDF and DOCX
# ---------------------------------------------------------------------------


def parse_pdf(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - pypdf is a core dependency
        raise DocumentRejectedError("PDF support requires 'pypdf'") from exc

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentRejectedError("encrypted PDFs are not supported")
        page_count = len(reader.pages)
    except DocumentRejectedError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise DocumentRejectedError(f"malformed PDF: {exc}") from exc
    if page_count > limits.max_pages:
        raise DocumentRejectedError(f"PDF has {page_count} pages; the limit is {limits.max_pages}")

    blocks: list[Block] = []
    failed_pages = 0
    extracted = 0
    for index, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception:
            failed_pages += 1
            continue
        extracted += len(page_text)
        if extracted > limits.max_extracted_chars:
            raise DocumentRejectedError("extracted text exceeds the configured character limit")
        blocks.extend(_paragraph_blocks(page_text, page=index))

    title: str | None = None
    try:
        if reader.metadata is not None and reader.metadata.title:
            title = str(reader.metadata.title)
    except Exception:
        title = None
    metadata: Metadata = {"page_count": page_count}
    if failed_pages:
        metadata["failed_pages"] = failed_pages
    return assemble(
        blocks,
        title=title,
        max_chars=limits.max_extracted_chars,
        page_count=page_count,
        extracted_metadata=metadata,
    )


def check_zip_safety(data: bytes, limits: IngestionSettings) -> None:
    """Reject ZIP containers that could exhaust memory when decompressed (zip bombs)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise DocumentRejectedError("corrupted ZIP container") from exc
    if len(infos) > limits.max_archive_entries:
        raise DocumentRejectedError("archive contains too many entries")
    total = 0
    for info in infos:
        total += info.file_size
        if total > limits.max_archive_uncompressed_bytes:
            raise DocumentRejectedError("archive expands beyond the configured size limit")
        if info.compress_size and info.file_size / info.compress_size > limits.max_archive_ratio:
            raise DocumentRejectedError("archive entry has a suspicious compression ratio")


def parse_docx(data: bytes, limits: IngestionSettings) -> ParsedDocument:
    check_zip_safety(data, limits)
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover - python-docx is a core dependency
        raise DocumentRejectedError("DOCX support requires 'python-docx'") from exc

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentRejectedError(f"malformed DOCX: {exc}") from exc

    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    title: str | None = None

    def path() -> tuple[str, ...]:
        return tuple(h for _, h in headings)

    try:
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                text = item.text
                if not text.strip():
                    continue
                style = (item.style.name if item.style is not None else "") or ""
                level = _docx_heading_level(style)
                if style == "Title":
                    title = title or text.strip()
                    blocks.append(Block(text, kind=SegmentKind.HEADING, heading_path=path()))
                elif level is not None:
                    while headings and headings[-1][0] >= level:
                        headings.pop()
                    headings.append((level, text.strip()))
                    blocks.append(Block(text, kind=SegmentKind.HEADING, heading_path=path()))
                else:
                    blocks.append(Block(text, heading_path=path()))
            elif isinstance(item, Table):
                for row in item.rows:
                    cells = _unique_cells(cell.text for cell in row.cells)
                    if cells:
                        blocks.append(
                            Block(
                                " | ".join(cells), kind=SegmentKind.TABLE_ROW, heading_path=path()
                            )
                        )
        core_title = document.core_properties.title
    except DocumentRejectedError:
        raise
    except Exception as exc:
        raise DocumentRejectedError(f"malformed DOCX content: {exc}") from exc
    return assemble(blocks, title=core_title or title, max_chars=limits.max_extracted_chars)


def _docx_heading_level(style: str) -> int | None:
    match = re.fullmatch(r"Heading (\d)", style)
    return int(match.group(1)) if match else None


def _unique_cells(cells: Iterator[str] | Any) -> list[str]:
    # Merged cells repeat the same text in python-docx; keep consecutive values once.
    result: list[str] = []
    for cell in cells:
        value = " ".join(cell.split())
        if value and (not result or result[-1] != value):
            result.append(value)
    return result


_PARSERS: dict[DocumentFormat, Parser] = {
    DocumentFormat.PDF: parse_pdf,
    DocumentFormat.DOCX: parse_docx,
    DocumentFormat.MARKDOWN: parse_markdown,
    DocumentFormat.HTML: parse_html,
    DocumentFormat.TEXT: parse_text,
    DocumentFormat.CSV: parse_csv,
    DocumentFormat.JSON: parse_json,
    DocumentFormat.JSONL: parse_jsonl,
}
