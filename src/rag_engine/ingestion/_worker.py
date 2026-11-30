"""Parser worker process, started by :class:`rag_engine.ingestion.sandbox.ParserSandbox`.

    python -P -m rag_engine.ingestion._worker --memory-mb N --max-request-bytes N [--entry M:F]

The worker limits itself *before* it reads any untrusted input:

- Linux and other POSIX systems: ``RLIMIT_AS`` caps the address space; on Linux the worker also
  asks to be killed when its parent dies. macOS does not enforce ``RLIMIT_AS``.
- Windows: the worker places itself in a Job Object that caps committed memory, forbids creating
  child processes and kills the process on an unhandled exception.

It then reports readiness and serves requests until stdin closes. Every message is a frame: a
4-byte big-endian length and a payload. A request is a JSON header frame (format and ingestion
limits) followed by a frame with the raw document bytes; the reply is one JSON frame. Replies are
JSON, never pickle, so a compromised worker cannot execute code in the parent by crafting one.

The original stdout is kept for frames only; ``sys.stdout`` and file descriptor 1 are redirected
to stderr so that output from parsing libraries cannot corrupt the protocol.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from collections.abc import Callable
from importlib import import_module
from typing import IO, Any

_HEADER = struct.Struct(">I")


def read_frame(stream: IO[bytes], max_bytes: int) -> bytes | None:
    """Read one frame; ``None`` at a clean end of stream. Frames over ``max_bytes`` are refused."""
    header = _read_exact(stream, _HEADER.size)
    if header is None:
        return None
    (size,) = _HEADER.unpack(header)
    if size > max_bytes:
        raise ValueError(f"frame of {size} bytes exceeds the limit of {max_bytes} bytes")
    payload = _read_exact(stream, size)
    if payload is None:
        raise EOFError("stream ended inside a frame")
    return payload


def write_frame(stream: IO[bytes], payload: bytes) -> None:
    stream.write(_HEADER.pack(len(payload)))
    stream.write(payload)
    stream.flush()


def _read_exact(stream: IO[bytes], size: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            if remaining == size and size:
                return None
            raise EOFError("stream ended inside a frame")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


# ---------------------------------------------------------------------------
# Self-imposed limits
# ---------------------------------------------------------------------------


# Defined per platform so that type checkers analyse only the branch for their target platform.
if sys.platform == "win32":

    def _apply_memory_limit(memory_bytes: int) -> None:
        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")
            ]

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job_object_extended_limit_information = 9
        limit_active_process = 0x00000008
        limit_process_memory = 0x00000100
        limit_die_on_unhandled_exception = 0x00000400

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = (
            limit_active_process | limit_process_memory | limit_die_on_unhandled_exception
        )
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = memory_bytes
        if not kernel32.SetInformationJobObject(
            job, job_object_extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        # The handle stays open for the life of the process; closing it is unnecessary.

else:

    def _apply_memory_limit(memory_bytes: int) -> None:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        if sys.platform.startswith("linux"):
            import ctypes
            import signal

            pr_set_pdeathsig = 1
            ctypes.CDLL(None, use_errno=True).prctl(pr_set_pdeathsig, signal.SIGKILL)


def apply_limits(memory_mb: int) -> None:
    _apply_memory_limit(memory_mb * 1024 * 1024)


# ---------------------------------------------------------------------------
# Serving
# ---------------------------------------------------------------------------


def _load_entry(spec: str) -> Callable[..., Any]:
    module, _, name = spec.partition(":")
    function = getattr(import_module(module), name)
    if not callable(function):
        raise TypeError(f"{spec} is not callable")
    return function  # type: ignore[no-any-return]


def _handle(entry: Callable[..., Any], header: bytes, data: bytes) -> dict[str, Any]:
    from rag_engine.config import IngestionSettings
    from rag_engine.core.errors import RagEngineError
    from rag_engine.ingestion.detect import DocumentFormat

    try:
        request = json.loads(header)
        limits = IngestionSettings.model_validate(request["limits"])
        parsed = entry(data, DocumentFormat(request["format"]), limits)
        return {"ok": True, "document": parsed.model_dump(mode="json")}
    except MemoryError:
        return {"ok": False, "code": "memory_limit", "message": "", "restart": True}
    except RagEngineError as exc:
        return {"ok": False, "code": exc.code, "message": str(exc)}
    except Exception as exc:
        return {
            "ok": False,
            "code": "document_rejected",
            "message": f"could not parse document ({type(exc).__name__})",
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rag_engine.ingestion._worker")
    parser.add_argument("--memory-mb", type=int, required=True)
    parser.add_argument("--max-request-bytes", type=int, required=True)
    parser.add_argument("--entry", default="rag_engine.ingestion.parsers:parse")
    parser.add_argument("--path", action="append", default=[])
    args = parser.parse_args(argv)

    protocol_out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer

    try:
        apply_limits(args.memory_mb)
        sys.path[:0] = args.path
        entry = _load_entry(args.entry)
    except Exception as exc:
        ready = {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
        write_frame(protocol_out, json.dumps(ready).encode())
        return 1
    write_frame(protocol_out, json.dumps({"ok": True}).encode())

    while True:
        header = read_frame(stdin, 1024 * 1024)
        if header is None:
            return 0
        data = read_frame(stdin, args.max_request_bytes)
        if data is None:
            return 0
        reply = _handle(entry, header, data)
        write_frame(protocol_out, json.dumps(reply).encode())
        if reply.get("restart"):
            return 2


if __name__ == "__main__":
    sys.exit(main())
