"""Context assembly: choose which retrieved evidence reaches the generation model.

Steps, in order:

1. relevance filtering against ``min_score`` (only meaningful for a known ``score_kind``);
2. redundancy removal (token-set Jaccard similarity with already selected items);
3. source diversity (at most ``max_chunks_per_document`` per document);
4. token budgeting, truncating the last item at a sentence or word boundary when worthwhile;
5. ordering (retrieval rank, or grouped by document in reading order) and marker assignment.

Every dropped candidate is reported with its reason so the decision is inspectable.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from rag_engine.config import ContextSettings
from rag_engine.core.models import AssembledContext, ContextItem, DroppedCandidate, RetrievedChunk
from rag_engine.core.protocols import TokenCounter
from rag_engine.retrieval.lexical import LexicalTokenizer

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
    def __init__(self, counter: TokenCounter, settings: ContextSettings) -> None:
        self._counter = counter
        self._settings = settings
        self._tokenizer = LexicalTokenizer(split_identifiers=False)

    def assemble(
        self, hits: Sequence[RetrievedChunk], *, budget_tokens: int | None = None
    ) -> AssembledContext:
        settings = self._settings
        budget = budget_tokens or settings.budget_tokens
        selected: list[tuple[RetrievedChunk, str, int, bool]] = []
        fingerprints: list[frozenset[str]] = []
        per_document: Counter[str] = Counter()
        dropped: list[DroppedCandidate] = []
        used = 0

        for hit in sorted(hits, key=lambda h: h.rank):
            if settings.min_score is not None and hit.score < settings.min_score:
                dropped.append(
                    DroppedCandidate(
                        chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="below_min_score"
                    )
                )
                continue
            terms = frozenset(self._tokenizer.tokenize(hit.chunk.text))
            if any(_jaccard(terms, seen) >= settings.dedup_jaccard for seen in fingerprints):
                dropped.append(
                    DroppedCandidate(
                        chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="duplicate"
                    )
                )
                continue
            document_id = hit.chunk.metadata.document_id
            cap = settings.max_chunks_per_document
            if cap is not None and per_document[document_id] >= cap:
                dropped.append(
                    DroppedCandidate(
                        chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="document_cap"
                    )
                )
                continue
            tokens = self._counter.count(hit.chunk.text)
            remaining = budget - used
            if tokens <= remaining:
                selected.append((hit, hit.chunk.text, tokens, False))
                used += tokens
            elif remaining >= settings.min_truncated_tokens:
                text = truncate_to_tokens(hit.chunk.text, self._counter, remaining)
                cut_tokens = self._counter.count(text)
                if text:
                    selected.append((hit, text, cut_tokens, True))
                    used += cut_tokens
                else:
                    dropped.append(
                        DroppedCandidate(
                            chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="budget"
                        )
                    )
                    continue
            else:
                dropped.append(
                    DroppedCandidate(
                        chunk_id=hit.chunk.id, retrieval_rank=hit.rank, reason="budget"
                    )
                )
                continue
            fingerprints.append(terms)
            per_document[document_id] += 1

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
            )
            for i, (hit, text, tokens, truncated) in enumerate(selected, 1)
        )
        return AssembledContext(
            items=items, token_count=used, budget_tokens=budget, dropped=tuple(dropped)
        )
