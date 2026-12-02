"""Multipart parts from paths, ``(name, data)`` tuples and open binary files."""

from __future__ import annotations

import mimetypes
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

FileInput = str | os.PathLike[str] | tuple[str, bytes | BinaryIO] | BinaryIO
Part = tuple[str, tuple[str, bytes | BinaryIO, str]]


def _part(field: str, file: FileInput, opened: list[BinaryIO]) -> Part:
    content: bytes | BinaryIO
    if isinstance(file, bytes | bytearray):
        raise TypeError("bytes need a file name: pass (name, data)")
    if isinstance(file, str | os.PathLike):
        path = Path(file)
        handle = path.open("rb")
        opened.append(handle)
        name, content = path.name, handle
    elif isinstance(file, tuple):
        name, content = file
    else:
        raw = getattr(file, "name", None)
        if not isinstance(raw, str) or not raw:
            raise ValueError("an open file needs a name; pass (name, file) instead")
        name, content = Path(raw).name, file
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return field, (name, content, kind)


@contextmanager
def multipart(uploads: Sequence[tuple[str, FileInput]]) -> Iterator[list[Part]]:
    """Yield httpx ``files=`` parts; files opened from paths are closed afterwards."""
    opened: list[BinaryIO] = []
    try:
        yield [_part(field, file, opened) for field, file in uploads]
    finally:
        for handle in opened:
            handle.close()
