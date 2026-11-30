"""Parsers run in a separate process with time and memory limits.

Hostile behaviour (endless loops, huge allocations, crashes, stdout noise, reading secrets) is
simulated with parser functions from a module written to a temporary directory, which the worker
imports instead of the real parser entry point.
"""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import make_docx, make_engine, make_pdf
from rag_engine.config import IngestionSettings, Settings
from rag_engine.core.errors import DocumentRejectedError
from rag_engine.engine import IngestionSource
from rag_engine.ingestion.detect import DocumentFormat
from rag_engine.ingestion.parsers import parse
from rag_engine.ingestion.sandbox import ParserSandbox

HOSTILE = """
import os, sys, time
from rag_engine.ingestion.parsers import parse

def spin(data, fmt, limits):
    while True:
        pass

def allocate(data, fmt, limits):
    hog = []
    while True:
        hog.append(bytearray(64 * 1024 * 1024))

def crash(data, fmt, limits):
    os._exit(3)

def noisy(data, fmt, limits):
    print("library chatter on stdout")
    sys.stdout.write("more chatter\\n")
    return parse(data, fmt, limits)

def environment(data, fmt, limits):
    return parse(" ".join(sorted(os.environ)).encode(), fmt, limits)

def huge(data, fmt, limits):
    from rag_engine.core.models import ParsedDocument
    return ParsedDocument(text="x" * 3_000_000, segments=())

def pid(data, fmt, limits):
    return parse(str(os.getpid()).encode(), fmt, limits)
"""

SAMPLES: dict[DocumentFormat, bytes] = {
    DocumentFormat.TEXT: "Plain text.\n\nSecond paragraph with ümlauts.".encode(),
    DocumentFormat.MARKDOWN: b"# Title\n\nIntro.\n\n## Part\n\n```\ncode\n```\n",
    DocumentFormat.HTML: b"<html><head><title>T</title></head><body><h1>H</h1><p>Body</p></body>",
    DocumentFormat.CSV: b"name,port\nhttp,80\nhttps,443\n",
    DocumentFormat.JSON: json.dumps({"a": {"b": [1, 2, "three"]}}).encode(),
    DocumentFormat.JSONL: b'{"id": 1, "text": "one"}\n{"id": 2, "text": "two"}\n',
}


@pytest.fixture
def hostile(tmp_path: Path) -> Path:
    (tmp_path / "hostile_parsers.py").write_text(textwrap.dedent(HOSTILE), encoding="utf-8")
    return tmp_path


def sandbox_with(
    hostile: Path, function: str, limits: IngestionSettings | None = None
) -> ParserSandbox:
    return ParserSandbox(
        limits or IngestionSettings(parse_timeout_s=10),
        entry=f"hostile_parsers:{function}",
        extra_path=[hostile],
    )


@pytest.fixture
def sandbox() -> Iterator[ParserSandbox]:
    box = ParserSandbox(IngestionSettings())
    yield box
    box.close()


def test_isolation_is_on_by_default() -> None:
    assert Settings().ingestion.isolation == "process"


class TestEquivalence:
    @pytest.mark.parametrize("fmt", list(SAMPLES))
    def test_text_formats(self, sandbox: ParserSandbox, fmt: DocumentFormat) -> None:
        limits = IngestionSettings()
        assert sandbox.parse(SAMPLES[fmt], fmt) == parse(SAMPLES[fmt], fmt, limits)

    def test_pdf_and_docx(self, sandbox: ParserSandbox) -> None:
        limits = IngestionSettings()
        pdf = make_pdf(["Page one.", "Page two."], title="Doc")
        docx = make_docx([("Heading 1", "Intro"), ("Normal", "Body text.")], table=[["a", "b"]])
        assert sandbox.parse(pdf, DocumentFormat.PDF) == parse(pdf, DocumentFormat.PDF, limits)
        assert sandbox.parse(docx, DocumentFormat.DOCX) == parse(docx, DocumentFormat.DOCX, limits)

    def test_parser_errors_keep_their_message(self, sandbox: ParserSandbox) -> None:
        deep = b"[" * 100 + b"]" * 100
        with pytest.raises(DocumentRejectedError) as in_process:
            parse(deep, DocumentFormat.JSON, IngestionSettings())
        with pytest.raises(DocumentRejectedError) as sandboxed:
            sandbox.parse(deep, DocumentFormat.JSON)
        assert str(sandboxed.value) == str(in_process.value)

    def test_one_worker_serves_many_documents(self, sandbox: ParserSandbox) -> None:
        for _ in range(20):
            sandbox.parse(SAMPLES[DocumentFormat.TEXT], DocumentFormat.TEXT)
        first = sandbox.worker_pid
        sandbox.parse(SAMPLES[DocumentFormat.TEXT], DocumentFormat.TEXT)
        assert sandbox.worker_pid == first is not None


class TestContainment:
    def test_endless_loop_hits_the_time_limit(self, hostile: Path) -> None:
        box = sandbox_with(hostile, "spin", IngestionSettings(parse_timeout_s=1.5))
        try:
            start = time.monotonic()
            with pytest.raises(DocumentRejectedError, match="time limit of 1.5 s"):
                box.parse(b"x", DocumentFormat.TEXT)
            assert time.monotonic() - start < 10
        finally:
            box.close()

    @pytest.mark.skipif(sys.platform == "darwin", reason="macOS does not enforce RLIMIT_AS")
    def test_huge_allocation_hits_the_memory_limit(self, hostile: Path) -> None:
        box = sandbox_with(hostile, "allocate", IngestionSettings(parse_memory_mb=256))
        try:
            with pytest.raises(DocumentRejectedError, match="memory limit of 256 MB"):
                box.parse(b"x", DocumentFormat.TEXT)
        finally:
            box.close()

    def test_crash_is_reported(self, hostile: Path) -> None:
        box = sandbox_with(hostile, "crash")
        try:
            with pytest.raises(DocumentRejectedError, match="parser process exited"):
                box.parse(b"x", DocumentFormat.TEXT)
        finally:
            box.close()

    @pytest.mark.parametrize("function", ["spin", "crash"])
    def test_worker_recovers_after_a_failure(self, hostile: Path, function: str) -> None:
        box = sandbox_with(hostile, function, IngestionSettings(parse_timeout_s=1))
        try:
            with pytest.raises(DocumentRejectedError):
                box.parse(b"x", DocumentFormat.TEXT)
            # The same sandbox keeps working with a fresh worker for the next document.
            box.entry = "rag_engine.ingestion.parsers:parse"
            assert box.parse(b"after", DocumentFormat.TEXT).text == "after"
        finally:
            box.close()

    def test_stdout_noise_does_not_break_the_protocol(self, hostile: Path) -> None:
        box = sandbox_with(hostile, "noisy")
        try:
            assert box.parse(b"quiet", DocumentFormat.TEXT).text == "quiet"
        finally:
            box.close()

    def test_secrets_are_not_passed_to_the_worker(
        self, hostile: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
        monkeypatch.setenv("RAG_ENGINE_SECRET_THING", "nope")
        box = sandbox_with(hostile, "environment")
        try:
            names = box.parse(b"", DocumentFormat.TEXT).text.split()
        finally:
            box.close()
        assert "OPENAI_API_KEY" not in names
        assert not [n for n in names if n.startswith("RAG_ENGINE")]

    def test_oversized_result_is_rejected(self, hostile: Path) -> None:
        """A worker that ignores max_extracted_chars cannot make the parent read a huge reply."""
        box = sandbox_with(hostile, "huge", IngestionSettings(max_extracted_chars=1000))
        try:
            with pytest.raises(DocumentRejectedError, match="response"):
                box.parse(b"x", DocumentFormat.TEXT)
        finally:
            box.close()

    def test_worker_is_recycled(self, hostile: Path) -> None:
        box = sandbox_with(hostile, "pid", IngestionSettings(worker_max_documents=3))
        try:
            pids = [int(box.parse(b"", DocumentFormat.TEXT).text) for _ in range(7)]
        finally:
            box.close()
        assert len(set(pids[:3])) == 1
        assert len(set(pids)) == 3

    def test_close_stops_the_worker(self, sandbox: ParserSandbox) -> None:
        sandbox.parse(b"x", DocumentFormat.TEXT)
        pid = sandbox.worker_pid
        assert pid is not None
        sandbox.close()
        assert sandbox.worker_pid is None
        assert not _alive(pid)


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFO
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class TestEngine:
    def test_sandboxed_ingestion_matches_in_process(self, tmp_path: Path) -> None:
        sources = [
            IngestionSource(data=SAMPLES[DocumentFormat.MARKDOWN], filename="a.md"),
            IngestionSource(data=make_pdf(["One.", "Two."]), filename="b.pdf"),
            IngestionSource(data=b"[" * 100 + b"]" * 100, filename="deep.json"),
        ]
        results = {}
        for isolation in ("process", "none"):
            with make_engine(tmp_path / isolation, ingestion={"isolation": isolation}) as rag:
                rag.create_collection("docs")
                report = rag.ingest_sources("docs", sources)
                results[isolation] = [
                    (i.status, i.chunk_count, i.error_code, i.error) for i in report.items
                ]
        assert results["process"] == results["none"]
        assert results["process"][2][2] == "document_rejected"

    def test_engine_close_stops_its_worker(self, tmp_path: Path) -> None:
        rag = make_engine(tmp_path, ingestion={"isolation": "process"})
        rag.create_collection("docs")
        rag.ingest_bytes("docs", b"hello", "a.txt")
        pid = rag.parser_sandbox.worker_pid if rag.parser_sandbox else None
        assert pid is not None
        rag.close()
        assert not _alive(pid)
