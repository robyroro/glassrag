"""Context assembly: choose which retrieved evidence reaches the generation model.

Steps, in order:

1. relevance filtering against ``min_score`` (only meaningful for a known ``score_kind``);
2. redundancy removal (token-set Jaccard similarity with already selected items);
3. source diversity (at most ``max_chunks_per_document`` per document, applied only when the
   hits come from more than one document: with a single document there is nothing to diversify);
4. token budgeting, truncating the last item at a sentence or word boundary when worthwhile;
5. ordering (retrieval rank, or grouped by document in reading order) and marker assignment.

With ``compression = "extractive"`` step 4 keeps sentences instead of whole chunks: every
sentence of the remaining candidates is scored against the query (BM25 over the candidate
sentences, or embedding similarity), mixed with its chunk's retrieval rank, and the best
sentences are added while they fit. Each chunk that kept a sentence becomes one item holding its
kept sentences, verbatim and in reading order, with gaps marked by `` … ``.

Every item records the character ranges of its chunk's text that it contains (``spans``), and
every dropped candidate is reported with its reason so the decision is inspectable.
"""

from __future__ import annotations

import math
import re
from collections import Counter, OrderedDict
from collections.abc import Sequence

import numpy as np

from rag_engine.chunking.strategies import sentence_spans
from rag_engine.config import ContextSettings
from rag_engine.core.errors import ConfigurationError
from rag_engine.core.models import (
    AssembledContext,
    ContextItem,
    DroppedCandidate,
    DropReason,
    RetrievedChunk,
)
from rag_engine.core.protocols import EmbeddingProvider, TokenCounter
from rag_engine.retrieval.lexical import ENGLISH_STOPWORDS, LexicalTokenizer

GAP = " … "
_VECTOR_CACHE_SIZE = 8192
# A selected item: the hit, its text, its token count, whether it was cut, and its spans.
_Selected = tuple[RetrievedChunk, str, int, bool, tuple[tuple[int, int], ...]]

_SENTENCE_BREAK = re.compile(r"[.!?\u3002\uff01\uff1f][\"'\u201d\u2019)\]]*\s")


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def truncate_to_tokens(text: str, counter: TokenCounter, max_tokens: int) -> str:
    """Cut ``text`` to at most ``max_tokens``, preferring the last sentence end, then a word end."""
    spans = counter.spans(text)
    if len(spans) <= max_tokens:
        return text
    if max_tokens <= 0:
        return ""
    hard_end = spans[max_tokens - 1][1]
    window = text[:hard_end]
    boundaries = [m.end() for m in _SENTENCE_BREAK.finditer(window)]
    if boundaries and boundaries[-1] > hard_end * 0.5:
        return window[: boundaries[-1]].rstrip()
    return window.rstrip()


class ContextAssembler:
    def __init__(
        self,
        counter: TokenCounter,
        settings: ContextSettings,
        *,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self._counter = counter
        self._settings = settings
        self._tokenizer = LexicalTokenizer(split_identifiers=False)
        # Sentences are short: function words would dominate their BM25 scores.
        self._scorer = LexicalTokenizer(split_identifiers=False, stopwords=ENGLISH_STOPWORDS)
        self._embedder = embedder
        self._vectors: OrderedDict[str, np.ndarray] = OrderedDict()
        if (
            settings.compression == "extractive"
            and settings.compression_scorer == "dense"
            and embedder is None
        ):
            raise ConfigurationError("context.compression_scorer 'dense' needs an embedding model")

    def assemble(
        self,
        hits: Sequence[RetrievedChunk],
        *,
        budget_tokens: int | None = None,
        query: str | None = None,
    ) -> AssembledContext:
        """Choose the context for ``hits``; ``query`` is needed for extractive compression.

        Without a query, compression falls back to whole chunks.
        """
        settings = self._settings
        budget = budget_tokens or settings.budget_tokens
        if settings.compression == "extractive" and query:
            selected, dropped, used = self._extractive(hits, budget, query)
        else:
            selected, dropped, used = self._whole_chunks(hits, budget)

        if settings.ordering == "document":
            # Group by the document of the best-ranked chunk, then keep reading order inside it.
            first_rank: dict[str, int] = {}
            for hit, *_ in selected:
                first_rank.setdefault(hit.chunk.metadata.document_id, hit.rank)
            selected.sort(
                key=lambda s: (
                    first_rank[s[0].chunk.metadata.document_id],
                    s[0].chunk.metadata.location.char_start,
                )
            )

        items = tuple(
            ContextItem(
                marker=i,
                chunk=hit.chunk,
                text=text,
                token_count=tokens,
                truncated=truncated,
                retrieval_rank=hit.rank,
                retrieval_score=hit.score,
                score_kind=hit.score_kind,
                spans=spans,
            )
            for i, (hit, text, tokens, truncated, spans) in enumerate(selected, 1)
        )
        return AssembledContext(
            items=items, token_count=used, budget_tokens=budget, dropped=tuple(dropped)
        )

    def _document_cap(self, hits: Sequence[RetrievedChunk]) -> int | None:
        """The per-document cap, or None when every hit comes from the same document.

        Measured on Qasper (questions over one paper): capping a single paper at 3 chunks cut the
        evidence in the context from 0.72 to 0.59 at 1,024 tokens and from 0.89 to 0.59 at 2,048.
        """
        if len({hit.chunk.metadata.document_id for hit in hits}) <= 1:
            return None
        return self._settings.max_chunks_per_document

    def _rejection(
        self,
        hit: RetrievedChunk,
        terms: frozenset[str],
        fingerprints: Sequence[frozenset[str]],
        per_document: Counter[str],
        cap: int | None,
    ) -> DropReason | None:
        settings = self._settings
        if settings.min_score is not None and hit.score < settings.min_score:
            return "below_min_score"
        if any(_jaccard(terms, seen) >= settings.dedup_jaccard for seen in fingerprints):
            return "duplicate"
        if cap is not None and per_document[hit.chunk.metadata.document_id] >= cap:
            return "document_cap"
        return None

    def _whole_chunks(
        self, hits: Sequence[RetrievedChunk], budget: int
    ) -> tuple[list[_Selected], list[DroppedCandidate], int]:
        """Whole chunks in rank order; the one that crosses the budget is truncated."""
        selected: list[_Selected] = []
        fingerprints: list[frozenset[str]] = []
        per_document: Counter[str] = Counter()
        cap = self._document_cap(hits)
        dropped: list[DroppedCandidate] = []
        used = 0
        for hit in sorted(hits, key=lambda h: h.rank):
            terms = frozenset(self._tokenizer.tokenize(hit.chunk.text))
            reason = self._rejection(hit, terms, fingerprints, per_document, cap)
            if reason is None:
                tokens = self._counter.count(hit.chunk.text)
                remaining = budget - used
                if tokens <= remaining:
                    text, cut = hit.chunk.text, False
                elif remaining >= self._settings.min_truncated_tokens:
                    text = truncate_to_tokens(hit.chunk.text, self._counter, remaining)
                    tokens, cut = self._counter.count(text), True
                else:
                    text = ""
                if not text:
                    reason = "budget"
            if reason is not None:
                dropped.append(
                    DroppedCandidate(chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason=reason)
                )
                continue
            # Truncation keeps a prefix of the chunk's text.
            selected.append((hit, text, tokens, cut, ((0, len(text)),)))
            used += tokens
            fingerprints.append(terms)
            per_document[hit.chunk.metadata.document_id] += 1
        return selected, dropped, used

    def _extractive(
        self, hits: Sequence[RetrievedChunk], budget: int, query: str
    ) -> tuple[list[_Selected], list[DroppedCandidate], int]:
        settings = self._settings
        eligible: list[RetrievedChunk] = []
        fingerprints: list[frozenset[str]] = []
        per_document: Counter[str] = Counter()
        cap = self._document_cap(hits)
        dropped: list[DroppedCandidate] = []
        for hit in sorted(hits, key=lambda h: h.rank):
            terms = frozenset(self._tokenizer.tokenize(hit.chunk.text))
            reason = self._rejection(hit, terms, fingerprints, per_document, cap)
            if reason is not None:
                dropped.append(
                    DroppedCandidate(chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason=reason)
                )
                continue
            eligible.append(hit)
            fingerprints.append(terms)
            per_document[hit.chunk.metadata.document_id] += 1

        # (chunk position, start, end, tokens) for every sentence of every eligible chunk.
        sentences: list[tuple[int, int, int, int]] = []
        for position, hit in enumerate(eligible):
            text = hit.chunk.text
            for start, end in sentence_spans(text, 0, len(text)) or [(0, len(text))]:
                tokens = self._counter.count(text[start:end])
                if tokens:
                    sentences.append((position, start, end, tokens))
        if not sentences:
            dropped.extend(
                DroppedCandidate(chunk_id=h.chunk.id, retrieval_rank=h.rank, reason="budget")
                for h in eligible
            )
            return [], dropped, 0

        relevance = _min_max(
            self._relevance(query, [eligible[p].chunk.text[s:e] for p, s, e, _ in sentences])
        )
        weight = settings.compression_rank_weight
        scores = [
            (1 - weight) * rel + weight * (1 - position / len(eligible))
            for rel, (position, *_rest) in zip(relevance, sentences, strict=True)
        ]
        order = sorted(range(len(sentences)), key=lambda i: (-scores[i], i))

        kept: dict[int, list[tuple[int, int]]] = {}
        item_tokens: dict[int, int] = {}
        used = 0
        smallest = min(t for *_rest, t in sentences)
        for i in order:
            position, start, end, tokens = sentences[i]
            if tokens > budget - used:
                continue
            spans = sorted([*kept.get(position, []), (start, end)])
            count = self._counter.count(_render(eligible[position].chunk.text, spans)[0])
            delta = count - item_tokens.get(position, 0)
            if used + delta > budget:
                continue
            kept[position] = spans
            item_tokens[position] = count
            used += delta
            if budget - used < smallest:
                break

        selected: list[_Selected] = []
        for position, hit in enumerate(eligible):
            if position not in kept:
                dropped.append(
                    DroppedCandidate(
                        chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="budget"
                    )
                )
                continue
            text, segments = _render(hit.chunk.text, kept[position])
            whole = len(kept[position]) == sum(1 for p, *_ in sentences if p == position)
            selected.append((hit, text, item_tokens[position], not whole, segments))
        return selected, dropped, used

    def _relevance(self, query: str, texts: Sequence[str]) -> list[float]:
        if self._settings.compression_scorer == "dense":
            return self._dense_relevance(query, texts)
        return self._lexical_relevance(query, texts)

    def _lexical_relevance(self, query: str, texts: Sequence[str]) -> list[float]:
        """BM25 of each text for the query, with statistics over ``texts`` (k1 1.2, b 0.75)."""
        query_terms = set(self._scorer.tokenize(query))
        frequencies = [self._scorer.term_frequencies(text) for text in texts]
        lengths = [sum(f.values()) for f in frequencies]
        average = sum(lengths) / len(lengths) or 1.0
        n = len(texts)
        idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5))
            for term in query_terms
            if (df := sum(1 for f in frequencies if term in f))
        }
        k1, b = 1.2, 0.75
        return [
            sum(
                weight * f[term] * (k1 + 1) / (f[term] + k1 * (1 - b + b * length / average))
                for term, weight in idf.items()
                if term in f
            )
            for f, length in zip(frequencies, lengths, strict=True)
        ]

    def _dense_relevance(self, query: str, texts: Sequence[str]) -> list[float]:
        if self._embedder is None:  # checked in __init__
            raise ConfigurationError("context.compression_scorer 'dense' needs an embedding model")
        missing = list(dict.fromkeys(t for t in texts if t not in self._vectors))
        if missing:
            for text, vector in zip(missing, self._embedder.embed_documents(missing), strict=True):
                self._vectors[text] = _unit(np.asarray(vector, dtype=np.float32))
        for text in texts:
            self._vectors.move_to_end(text)
        while len(self._vectors) > _VECTOR_CACHE_SIZE:
            self._vectors.popitem(last=False)
        q = _unit(np.asarray(self._embedder.embed_query(query), dtype=np.float32))
        return [float(self._vectors[text] @ q) for text in texts]


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


def _min_max(values: Sequence[float]) -> list[float]:
    low, high = min(values), max(values)
    if high <= low:
        return [0.0 for _ in values]
    return [(v - low) / (high - low) for v in values]


def _render(text: str, spans: Sequence[tuple[int, int]]) -> tuple[str, tuple[tuple[int, int], ...]]:
    """Kept sentences in reading order; adjacent ones stay contiguous, gaps become `` … ``."""
    segments: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if segments and not text[segments[-1][1] : start].strip():
            segments[-1] = (segments[-1][0], end)
        else:
            segments.append((start, end))
    return GAP.join(text[s:e] for s, e in segments), tuple(segments)
