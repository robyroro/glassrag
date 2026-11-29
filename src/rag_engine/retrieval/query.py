"""Query processing.

The default pipeline only normalizes text: no model calls happen on the default retrieval path.
Rewriting, decomposition, multi-query expansion or language detection can be added as
:class:`QueryTransform` implementations without changing retrievers.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from rag_engine.core.errors import InvalidInputError

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


@dataclass(frozen=True, slots=True)
class ProcessedQuery:
    original: str
    text: str
    applied: tuple[str, ...] = ()


class QueryTransform(Protocol):
    name: str

    def __call__(self, query: ProcessedQuery) -> ProcessedQuery: ...


class NormalizeWhitespace:
    name = "normalize"

    def __call__(self, query: ProcessedQuery) -> ProcessedQuery:
        text = unicodedata.normalize("NFC", query.text)
        text = " ".join(_CONTROL_RE.sub(" ", text).split())
        return replace(query, text=text)


class QueryProcessor:
    def __init__(self, transforms: Sequence[QueryTransform] | None = None) -> None:
        self._transforms: tuple[QueryTransform, ...] = tuple(transforms or (NormalizeWhitespace(),))

    def process(self, text: str) -> ProcessedQuery:
        query = ProcessedQuery(original=text, text=text)
        for transform in self._transforms:
            query = transform(query)
            query = replace(query, applied=(*query.applied, transform.name))
        if not query.text.strip():
            raise InvalidInputError("the query is empty after normalization")
        return query
