from __future__ import annotations

import io
import json
import zipfile

import pytest

from helpers import make_docx, make_pdf
from rag_engine.config import IngestionSettings
from rag_engine.core.errors import DocumentRejectedError, UnsupportedFormatError
from rag_engine.core.models import SegmentKind
from rag_engine.ingestion.detect import DocumentFormat, detect_format
from rag_engine.ingestion.normalize import EmptyDocumentError, normalize_text
from rag_engine.ingestion.parsers import decode_text, parse

LIMITS = IngestionSettings()


class TestDetection:
    def test_magic_bytes_win_over_extension(self) -> None:
        assert detect_format(make_pdf(["x"]), "notes.txt") is DocumentFormat.PDF

    def test_extension_mismatch_is_rejected(self) -> None:
        with pytest.raises(DocumentRejectedError):
            detect_format(b"plain text", "report.pdf")

    def test_docx_detected_from_zip_content(self) -> None:
        assert detect_format(make_docx([("Normal", "hi")]), None) is DocumentFormat.DOCX

    def test_other_zip_archives_are_unsupported(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("a.txt", "hello")
        with pytest.raises(UnsupportedFormatError):
            detect_format(buffer.getvalue(), "a.zip")

    @pytest.mark.parametrize("data", [b"\x89PNG\r\n\x1a\nxxxx", b"MZ\x90\x00", b"\x7fELF\x02"])
    def test_binary_formats_are_unsupported(self, data: bytes) -> None:
        with pytest.raises(UnsupportedFormatError):
            detect_format(data, None)

    @pytest.mark.parametrize(
        "data",
        [
            b"GIF87a\x01\x00\x01\x00",
            b"GIF89a\x01\x00\x01\x00",
            b"Rar!\x1a\x07\x00\xcf\x90",
            b"Rar!\x1a\x07\x01\x00",
        ],
    )
    def test_gif_and_rar_magic_numbers_are_unsupported(self, data: bytes) -> None:
        with pytest.raises(UnsupportedFormatError, match="GIF image|RAR archive"):
            detect_format(data, None)

    def test_pe_header_is_unsupported(self) -> None:
        dos_header = bytearray(64)
        dos_header[:2] = b"MZ"
        dos_header[0x3C:0x40] = (64).to_bytes(4, "little")
        data = bytes(dos_header) + b"PE\x00\x00" + b"\x4c\x01" + bytes(18)
        with pytest.raises(UnsupportedFormatError, match="Windows executable"):
            detect_format(data, None)

    @pytest.mark.parametrize(
        "data",
        [
            b"MZEE wa kijiji alisema kwamba mvua itanyesha kesho asubuhi, kwa hiyo wakulima "
            b"walianza kupanda mbegu zao mapema.",
            b"MZ",
            b"GIF8 is how this text starts, and it is not an image.",
            b"Rar! said the lion, and the whole savannah went quiet.",
        ],
    )
    def test_text_starting_like_a_signature_is_text(self, data: bytes) -> None:
        assert detect_format(data, None) is DocumentFormat.TEXT

    def test_nul_bytes_mean_binary(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            detect_format(b"abc\x00def", "file.txt")

    def test_unknown_extension_is_unsupported(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            detect_format(b"text", "program.exe")

    def test_sniffing_without_extension(self) -> None:
        assert detect_format(b"<!DOCTYPE html><p>x</p>", None) is DocumentFormat.HTML
        assert detect_format(b'{"a": 1}', None) is DocumentFormat.JSON
        assert detect_format(b"{not json", None) is DocumentFormat.TEXT
        assert detect_format(b"# Title", None, "text/markdown") is DocumentFormat.MARKDOWN


class TestNormalization:
    def test_whitespace_and_controls(self) -> None:
        assert normalize_text("a  b\r\n\x00c\u200b\n\n\n\nd") == "a b\nc\n\nd"

    def test_unicode_is_nfc(self) -> None:
        assert normalize_text("é") == "é"

    def test_code_keeps_indentation(self) -> None:
        assert normalize_text("  def f():\n      return 1  ", preserve_whitespace=True) == (
            "  def f():\n      return 1"
        )

    def test_decoding_fallbacks(self) -> None:
        assert decode_text("café".encode()) == ("café", "utf-8")
        assert decode_text("café".encode("cp1252")) == ("café", "cp1252")
        assert decode_text(b"\xef\xbb\xbfhi")[0] == "hi"
        assert decode_text("hi".encode("utf-16"))[0] == "hi"


class TestParsers:
    def test_markdown_structure(self) -> None:
        data = (
            b"---\ntitle: Front Matter Title\n---\n# Guide\n\nIntro text.\n\n## Install\n\n"
            b"```bash\n# not a heading\npip install x\n```\n\nSetext\n------\n\nBody."
        )
        doc = parse(data, DocumentFormat.MARKDOWN, LIMITS)
        assert doc.title == "Front Matter Title"
        assert "title:" not in doc.text
        kinds = [s.kind for s in doc.segments]
        assert SegmentKind.CODE in kinds
        code = next(s for s in doc.segments if s.kind is SegmentKind.CODE)
        assert code.heading_path == ("Guide", "Install")
        assert "# not a heading" in doc.text[code.start : code.end]
        assert doc.segments[-1].heading_path == ("Guide", "Setext")

    def test_html_skips_scripts_and_keeps_structure(self) -> None:
        html = (
            b"<html><head><title>Page</title><style>p{}</style></head><body>"
            b"<script>alert('x')</script><h1>Top</h1><p>Hello &amp; welcome</p>"
            b"<h2>Table</h2><table><tr><th>k</th><th>v</th></tr><tr><td>a</td><td>1</td></tr></table>"
            b"<pre>  keep  spacing</pre></body></html>"
        )
        doc = parse(html, DocumentFormat.HTML, LIMITS)
        assert doc.title == "Page"
        assert "alert" not in doc.text and "p{}" not in doc.text
        assert "Hello & welcome" in doc.text
        rows = [doc.text[s.start : s.end] for s in doc.segments if s.kind is SegmentKind.TABLE_ROW]
        assert rows == ["k | v", "a | 1"]
        assert "  keep  spacing" in doc.text

    def test_csv_rows_carry_labels(self) -> None:
        doc = parse(b"name,port\nssh,22\n\nhttps,443\n", DocumentFormat.CSV, LIMITS)
        assert doc.text.split("\n\n") == ["name: ssh | port: 22", "name: https | port: 443"]
        assert [s.label for s in doc.segments] == ["row 1", "row 3"] or [
            s.label for s in doc.segments
        ] == [
            "row 1",
            "row 2",
        ]

    def test_csv_row_limit(self) -> None:
        with pytest.raises(DocumentRejectedError):
            parse(b"a\n" + b"1\n" * 20, DocumentFormat.CSV, IngestionSettings(max_csv_rows=5))

    def test_json_flattening(self) -> None:
        data = json.dumps({"title": "Ports", "ports": [{"port": 22, "service": "SSH"}]}).encode()
        doc = parse(data, DocumentFormat.JSON, LIMITS)
        assert doc.title == "Ports"
        assert "ports[0].port: 22" in doc.text and "ports[0].service: SSH" in doc.text

    def test_json_depth_limit(self) -> None:
        deep = "[" * 100 + "]" * 100
        with pytest.raises(DocumentRejectedError):
            parse(deep.encode(), DocumentFormat.JSON, IngestionSettings(max_json_depth=50))

    def test_jsonl_records(self) -> None:
        doc = parse(b'{"a": 1}\n\n{"a": 2}\n', DocumentFormat.JSONL, LIMITS)
        assert [s.label for s in doc.segments] == ["line 1", "line 3"]

    def test_jsonl_reports_bad_line(self) -> None:
        with pytest.raises(DocumentRejectedError, match="line 2"):
            parse(b'{"a": 1}\n{oops\n', DocumentFormat.JSONL, LIMITS)

    def test_pdf_pages_are_tracked(self) -> None:
        doc = parse(
            make_pdf(["First page text", "Second page text"], title="Manual"),
            DocumentFormat.PDF,
            LIMITS,
        )
        assert doc.title == "Manual"
        assert doc.page_count == 2
        assert [s.page for s in doc.segments] == [1, 2]
        assert "Second page text" in doc.text

    def test_pdf_page_limit(self) -> None:
        with pytest.raises(DocumentRejectedError, match="pages"):
            parse(make_pdf(["a", "b", "c"]), DocumentFormat.PDF, IngestionSettings(max_pages=2))

    def test_corrupted_pdf_is_rejected(self) -> None:
        with pytest.raises(DocumentRejectedError):
            parse(b"%PDF-1.4\n garbage without objects", DocumentFormat.PDF, LIMITS)

    def test_docx_headings_and_tables(self) -> None:
        data = make_docx(
            [("Title", "Handbook"), ("Heading 1", "Security"), ("Normal", "Rotate keys yearly.")],
            table=[["key", "owner"], ["api", "ops"]],
        )
        doc = parse(data, DocumentFormat.DOCX, LIMITS)
        assert doc.title == "Handbook"
        body = next(s for s in doc.segments if "Rotate" in doc.text[s.start : s.end])
        assert body.heading_path == ("Security",)
        assert "api | ops" in doc.text

    def test_docx_zip_bomb_is_rejected(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", b"0" * 5_000_000)
        with pytest.raises(DocumentRejectedError, match="compression ratio|size limit"):
            parse(buffer.getvalue(), DocumentFormat.DOCX, LIMITS)

    def test_empty_document(self) -> None:
        with pytest.raises(EmptyDocumentError):
            parse(b"   \n\n  ", DocumentFormat.TEXT, LIMITS)

    def test_oversized_file(self) -> None:
        with pytest.raises(DocumentRejectedError, match="exceeds"):
            parse(b"x" * 100, DocumentFormat.TEXT, IngestionSettings(max_file_bytes=10))

    def test_character_limit(self) -> None:
        with pytest.raises(DocumentRejectedError, match="characters"):
            parse(b"word " * 100, DocumentFormat.TEXT, IngestionSettings(max_extracted_chars=50))

    def test_offsets_index_normalized_text(self) -> None:
        doc = parse(b"Alpha\n\n\n\nBeta   gamma", DocumentFormat.TEXT, LIMITS)
        assert [doc.text[s.start : s.end] for s in doc.segments] == ["Alpha", "Beta gamma"]
