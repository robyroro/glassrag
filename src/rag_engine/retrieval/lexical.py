"""Lexical tokenization for sparse retrieval.

Design goals:

* exact matching of technical identifiers: ``ERR_CONN_RESET``, ``v1.2.3``, ``HTTP/2``, ``C++``
  are indexed as whole terms *and* (optionally) as their parts, so both precise and partial
  queries match;
* language-neutral defaults: Unicode-aware word matching, NFKC + casefold normalization, and no
  stemming or stopword removal unless configured;
* CJK text, which has no spaces, is indexed as overlapping character bigrams.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

_TERM_RE = re.compile(r"\w+(?:[.\-/:']\w+)*(?:\+\+|#)?", re.UNICODE)
_PART_SPLIT_RE = re.compile(r"[_.\-/:']+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]+")
MAX_TERM_LENGTH = 64

# A deliberately short list: BM25's IDF already discounts frequent terms. Kept optional.
ENGLISH_STOPWORDS = frozenset(
    (
        "a an and are as at be but by for from has have if in into is it its of on or such that "
        "the their then there these they this to was were will with"
    ).split()
)


class LexicalTokenizer:
    def __init__(self, *, split_identifiers: bool = True, stopwords: Iterable[str] = ()) -> None:
        self.split_identifiers = split_identifiers
        self.stopwords = frozenset(stopwords)

    def tokenize(self, text: str) -> list[str]:
        text = unicodedata.normalize("NFKC", text)
        terms: list[str] = []
        for match in _TERM_RE.finditer(text):
            raw = match.group()
            if _CJK_RE.search(raw):
                terms.extend(self._cjk_terms(raw))
                continue
            term = raw.casefold()
            if len(term) > MAX_TERM_LENGTH or term in self.stopwords:
                continue
            terms.append(term)
            if self.split_identifiers:
                terms.extend(self._parts(raw, term))
        return terms

    def term_frequencies(self, text: str) -> Counter[str]:
        return Counter(self.tokenize(text))

    def _parts(self, raw: str, whole: str) -> list[str]:
        pieces = [p for p in _PART_SPLIT_RE.split(raw.rstrip("+#")) if p]
        expanded: list[str] = []
        for piece in pieces:
            expanded.extend(p for p in _CAMEL_RE.split(piece) if p)
        parts = [p.casefold() for p in expanded]
        if len(parts) <= 1:
            return []
        return [p for p in parts if p != whole and p not in self.stopwords]

    @staticmethod
    def _cjk_terms(raw: str) -> list[str]:
        terms: list[str] = []
        cursor = 0
        for run in _CJK_RE.finditer(raw):
            prefix = raw[cursor : run.start()].casefold()
            if prefix.strip("_"):
                terms.append(prefix)
            chars = run.group()
            if len(chars) == 1:
                terms.append(chars)
            else:
                terms.extend(chars[i : i + 2] for i in range(len(chars) - 1))
            cursor = run.end()
        suffix = raw[cursor:].casefold()
        if suffix.strip("_"):
            terms.append(suffix)
        return terms


def build_tokenizer(*, stopwords: str, split_identifiers: bool) -> LexicalTokenizer:
    words: frozenset[str] = ENGLISH_STOPWORDS if stopwords == "english" else frozenset()
    return LexicalTokenizer(split_identifiers=split_identifiers, stopwords=words)
