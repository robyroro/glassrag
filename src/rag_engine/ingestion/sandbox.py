"""Run parsers in a separate worker process with time and memory limits.

Parsers handle untrusted bytes with third-party libraries (pypdf, python-docx). A crafted file
could make them loop, allocate without bound or crash. :class:`ParserSandbox` keeps one worker
process (see :mod:`rag_engine.ingestion._worker`) and sends it one document at a time:

- **Time**: the parent enforces ``ingestion.parse_timeout_s`` on wall-clock time and kills the
  worker when it is exceeded.
- **Memory**: the worker caps its own memory at ``ingestion.parse_memory_mb`` before it reads
  any input (address space on POSIX, committed memory via a Job Object on Windows). macOS does
  not enforce the POSIX limit.
- **Crashes**: a worker that exits fails only the current document.
- **Secrets**: the worker gets a minimal environment, without API keys or ``RAG_ENGINE_*``
  settings.
- **Replies** are JSON with a size cap derived from ``ingestion.max_extracted_chars``, so even a
  compromised worker cannot execute code in the parent or exhaust its memory with a reply.

The worker is reused across documents, replaced after any failure, and recycled after
``ingestion.worker_max_documents`` documents. It does not restrict file system or network access;
run ingestion of untrusted files in a container for that.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Any

from rag_engine.config import IngestionSettings
from rag_engine.core.errors import (
    ConfigurationError,
    DocumentRejectedError,
    InvalidInputError,
    RagEngineError,
    UnsupportedFormatError,
)
from rag_engine.core.models import ParsedDocument
from rag_engine.ingestion._worker import read_frame, write_frame
from rag_engine.ingestion.detect import DocumentFormat

logger = logging.getLogger(__name__)

DEFAULT_ENTRY = "rag_engine.ingestion.parsers:parse"
# Time allowed for the worker to start and apply its limits.
_STARTUP_TIMEOUT_S = 60.0
# Environment variables the worker may see. Everything else, including credentials, is dropped.
_ENV_ALLOWLIST = (
    "PATH",
    "PYTHONPATH",
    "PYTHONHOME",
    "VIRTUAL_ENV",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "WINDIR",
)
_ERRORS: dict[str, type[RagEngineError]] = {
    error.code: error
    for error in (InvalidInputError, UnsupportedFormatError, DocumentRejectedError)
}


class _WorkerFailedError(Exception):
    """The worker did not produce a valid reply; it must be replaced."""


class ParserSandbox:
    def __init__(
        self,
        limits: IngestionSettings,
        *,
        entry: str = DEFAULT_ENTRY,
        extra_path: Sequence[Path] = (),
    ) -> None:
        self.limits = limits
        #: ``module:function`` the worker calls; tests substitute misbehaving parsers.
        self.entry = entry
        self._extra_path = [str(Path(p).resolve()) for p in extra_path]
        self._process: subprocess.Popen[bytes] | None = None
        self._served = 0
        self._lock = threading.Lock()

    @property
    def worker_pid(self) -> int | None:
        process = self._process
        return process.pid if process is not None and process.poll() is None else None

    def parse(self, data: bytes, fmt: DocumentFormat) -> ParsedDocument:
        limits = self.limits
        if len(data) > limits.max_file_bytes:  # also checked by the parser; fail before copying
            raise DocumentRejectedError(
                f"file size {len(data)} bytes exceeds the limit of {limits.max_file_bytes} bytes"
            )
        header = json.dumps({"format": fmt.value, "limits": limits.model_dump(mode="json")})
        with self._lock:
            if self._served >= limits.worker_max_documents:
                self._stop()
            process = self._process or self._start()
            self._served += 1
            try:
                reply = self._exchange(process, header.encode(), data, limits.parse_timeout_s)
            except TimeoutError:
                self._stop()
                raise DocumentRejectedError(
                    f"parsing exceeded the time limit of {limits.parse_timeout_s:g} s"
                ) from None
            except _WorkerFailedError as exc:
                try:
                    code: int | None = process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    code = None
                self._stop()
                if code is not None:
                    raise DocumentRejectedError(
                        f"the parser process exited unexpectedly (exit code {code})"
                    ) from None
                raise DocumentRejectedError(f"invalid parser response: {exc}") from None
            if reply.get("restart"):
                self._stop()
        return self._result(reply)

    def close(self) -> None:
        with self._lock:
            self._stop()

    # -- worker lifecycle ---------------------------------------------------

    def _command(self) -> list[str]:
        limits = self.limits
        command = [
            sys.executable,
            "-P",  # do not put the working directory on sys.path
            "-m",
            "rag_engine.ingestion._worker",
            "--memory-mb",
            str(limits.parse_memory_mb),
            "--max-request-bytes",
            str(limits.max_file_bytes),
            "--entry",
            self.entry,
        ]
        for path in self._extra_path:
            command += ["--path", path]
        return command

    def _start(self) -> subprocess.Popen[bytes]:
        env = {name: os.environ[name] for name in _ENV_ALLOWLIST if name in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        process = subprocess.Popen(  # noqa: S603 - fixed command: this interpreter, our module
            self._command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
            close_fds=True,
            creationflags=flags,
        )
        self._process = process
        self._served = 0
        try:
            ready = self._read_reply(process, _STARTUP_TIMEOUT_S)
        except (TimeoutError, _WorkerFailedError) as exc:
            self._stop()
            raise ConfigurationError(f"the parser worker did not start: {exc}") from None
        if not ready.get("ok"):
            self._stop()
            raise ConfigurationError(
                f"the parser worker could not apply its limits ({ready.get('message')}); "
                "set ingestion.isolation = 'none' to parse in-process instead"
            )
        logger.debug("started parser worker %d", process.pid)
        return process

    def _stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - kill() does not fail this way
            logger.warning("parser worker %d did not exit after kill", process.pid)
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()

    # -- protocol -----------------------------------------------------------

    def _max_reply_bytes(self) -> int:
        # JSON escapes a character into at most 12 bytes (a surrogate pair); segments add less.
        return 16 * self.limits.max_extracted_chars + 1024 * 1024

    def _exchange(
        self, process: subprocess.Popen[bytes], header: bytes, data: bytes, timeout: float
    ) -> dict[str, Any]:
        def send() -> None:
            stdin = _stream(process.stdin)
            write_frame(stdin, header)
            write_frame(stdin, data)

        return self._read_reply(process, timeout, before=send)

    def _read_reply(
        self, process: subprocess.Popen[bytes], timeout: float, before: Any = None
    ) -> dict[str, Any]:
        """Run ``before`` and read one reply in a helper thread, so the parent can time out."""
        outcome: dict[str, Any] = {}

        def run() -> None:
            try:
                if before is not None:
                    before()
                outcome["frame"] = read_frame(_stream(process.stdout), self._max_reply_bytes())
            except Exception as exc:
                outcome["error"] = exc

        thread = threading.Thread(target=run, name="parser-sandbox-io", daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            if process.poll() is None:
                process.kill()  # unblocks the helper thread
            thread.join(10)
            raise TimeoutError
        error = outcome.get("error")
        if isinstance(error, ValueError) and "exceeds the limit" in str(error):
            raise _WorkerFailedError(f"response too large ({error})")
        if error is not None or outcome.get("frame") is None:
            raise _WorkerFailedError(str(error or "no response"))
        try:
            reply = json.loads(outcome["frame"])
        except ValueError as exc:
            raise _WorkerFailedError("malformed response") from exc
        if not isinstance(reply, dict):
            raise _WorkerFailedError("malformed response")
        return reply

    def _result(self, reply: dict[str, Any]) -> ParsedDocument:
        if reply.get("ok"):
            try:
                return ParsedDocument.model_validate(reply.get("document"))
            except ValueError:
                raise DocumentRejectedError("invalid parser response: bad document") from None
        code = str(reply.get("code", ""))
        if code == "memory_limit":
            raise DocumentRejectedError(
                f"parsing exceeded the memory limit of {self.limits.parse_memory_mb} MB"
            )
        message = str(reply.get("message") or "could not parse document")
        raise _ERRORS.get(code, DocumentRejectedError)(message)


def _stream(stream: IO[bytes] | None) -> IO[bytes]:
    if stream is None:  # pragma: no cover - always created with PIPE
        raise _WorkerFailedError("worker pipe is closed")
    return stream
