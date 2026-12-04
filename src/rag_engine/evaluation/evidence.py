"""Passage-level evaluation: how much of the annotated evidence the retrieved chunks contain.

Document-level metrics cannot tell chunking strategies apart when every strategy finds the right
document; what differs is whether the chunks a model would read contain the passage that answers
the question. Given evidence passages (verbatim text of the judged document) this module

1. locates each passage in the document's extracted text, the same text whose character offsets
   chunk provenance refers to (``SourceLocation.char_start``/``char_end``);
2. fills a token budget with retrieved chunks in rank order (the chunk that crosses the budget is
   cut proportionally by characters, so every strategy reads at most the same number of tokens);
3. measures, per annotator, the mean fraction of evidence characters inside the selected spans and
   keeps the best annotator (as Qasper's evidence F1 takes the best reference).

``evidence_recall@B`` is that coverage; ``evidence_hit@B`` is 1 when at least one passage is at
least half covered. Both are deterministic; no model judges them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rag_engine.ingestion.normalize import normalize_text

HIT_THRESHOLD = 0.5


@dataclass(frozen=True)
class SelectedChunk:
    document: str
    char_start: int
    char_end: int
    token_count: int


def locate(text: str, passage: str) -> tuple[int, int] | None:
    """Character span of ``passage`` in ``text``, tolerant of whitespace differences."""
    normalized = normalize_text(passage)
    if not normalized:
        return None
    start = text.find(normalized)
    if start >= 0:
        return start, start + len(normalized)
    tokens = normalized.split()
    match = re.search(r"\s+".join(re.escape(t) for t in tokens), text)
    return (match.start(), match.end()) if match else None


@dataclass(frozen=True)
class LocatedEvidence:
    """Evidence of one query: per annotator, ``(document, start, end)`` spans."""

    sets: tuple[tuple[tuple[str, int, int], ...], ...]
    passages: int
    unlocated: int


def locate_evidence(
    evidence: Sequence[Sequence[str]], documents: dict[str, str]
) -> LocatedEvidence:
    """Find each annotator's passages in the judged documents' texts (``{doc id: text}``)."""
    sets = []
    total = unlocated = 0
    for annotator in evidence:
        spans = []
        for passage in annotator:
            total += 1
            found = None
            for doc_id, text in documents.items():
                span = locate(text, passage)
                if span is not None:
                    found = (doc_id, *span)
                    break
            if found is None:
                unlocated += 1
            else:
                spans.append(found)
        if spans:
            sets.append(tuple(spans))
    return LocatedEvidence(sets=tuple(sets), passages=total, unlocated=unlocated)


def select(chunks: Iterable[SelectedChunk], budget: int) -> dict[str, list[tuple[int, int]]]:
    """Spans read within ``budget`` tokens, taking chunks in rank order."""
    spans: dict[str, list[tuple[int, int]]] = {}
    used = 0
    for chunk in chunks:
        if used >= budget:
            break
        length = chunk.char_end - chunk.char_start
        if chunk.token_count <= 0 or length <= 0:
            continue
        end = chunk.char_end
        if used + chunk.token_count > budget:
            end = chunk.char_start + int(length * (budget - used) / chunk.token_count)
        if end > chunk.char_start:
            spans.setdefault(chunk.document, []).append((chunk.char_start, end))
        used += chunk.token_count
    return spans


def _covered(spans: Sequence[tuple[int, int]], start: int, end: int) -> int:
    covered = 0
    cursor = start
    for span_start, span_end in sorted(spans):
        s, e = max(span_start, cursor), min(span_end, end)
        if e > s:
            covered += e - s
            cursor = e
        if cursor >= end:
            break
    return covered


def coverage(spans: dict[str, list[tuple[int, int]]], document: str, start: int, end: int) -> float:
    return _covered(spans.get(document, []), start, end) / (end - start) if end > start else 0.0


def span_scores(
    spans: dict[str, list[tuple[int, int]]], evidence: LocatedEvidence
) -> tuple[float, float]:
    """Evidence recall (best annotator) and hit of the text read, given as spans per document."""
    best = 0.0
    hit = 0.0
    for annotator in evidence.sets:
        covers = [coverage(spans, doc, start, end) for doc, start, end in annotator]
        best = max(best, sum(covers) / len(covers))
        if any(c >= HIT_THRESHOLD for c in covers):
            hit = 1.0
    return best, hit


def evidence_metrics(
    chunks: Sequence[SelectedChunk], evidence: LocatedEvidence, budgets: Sequence[int]
) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for budget in budgets:
        recall, hit = span_scores(select(chunks, budget), evidence)
        metrics[f"evidence_recall@{budget}"] = recall
        metrics[f"evidence_hit@{budget}"] = hit
    return metrics
