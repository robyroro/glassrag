"""Citation extraction and validation.

Citations come only from markers the model wrote *and* that exist in the assembled context. A
marker that does not correspond to a provided source is reported as invalid and never turned into a
citation, so the model cannot introduce sources the engine did not retrieve.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from rag_engine.chunking.strategies import sentence_spans
from rag_engine.core.models import AnswerStatus, AssembledContext, Citation, ContextItem
from rag_engine.grounding.prompts import ABSTAIN_TOKEN
from rag_engine.retrieval.lexical import ENGLISH_STOPWORDS, LexicalTokenizer

if TYPE_CHECKING:
    from rag_engine.grounding.entailment import EntailmentScorer

_MARKER_GROUP_RE = re.compile(r"\[(\s*\d{1,4}(?:\s*[,;]\s*\d{1,4})*\s*)\]")
_tokenizer = LexicalTokenizer(split_identifiers=False)


@dataclass(frozen=True, slots=True)
class GroundingCheck:
    status: AnswerStatus
    citations: tuple[Citation, ...]
    invalid_markers: tuple[int, ...]
    abstain_reason: str | None


def extract_markers(text: str) -> list[int]:
    """Markers in order of first appearance, e.g. ``"a [2] b [1, 3]"`` → ``[2, 1, 3]``."""
    seen: dict[int, None] = {}
    for group in _MARKER_GROUP_RE.finditer(text):
        for number in re.split(r"[,;]", group.group(1)):
            seen.setdefault(int(number), None)
    return list(seen)


def is_abstention(text: str) -> bool:
    stripped = text.strip().strip("*_`\"'").strip()
    return stripped.upper().startswith(ABSTAIN_TOKEN) and len(stripped) <= len(ABSTAIN_TOKEN) + 80


def select_excerpt(item: ContextItem, query: str, max_chars: int = 320) -> str:
    """Pick the sentence(s) of the cited chunk that overlap most with the query.

    A compressed item holds several separate pieces of its chunk; the excerpt stays inside one of
    them, so it is always verbatim text of the chunk.
    """
    if len(item.spans) > 1:
        pieces = [item.chunk.text[start:end] for start, end in item.spans]
    else:
        pieces = [item.text]
    candidates = [(piece, sentence_spans(piece, 0, len(piece))) for piece in pieces]
    flat = [(p, i) for p, (_, spans) in enumerate(candidates) for i in range(len(spans))]
    if not flat:
        return item.text[:max_chars]
    query_terms = set(_tokenizer.tokenize(query))

    def overlap(position: tuple[int, int]) -> int:
        text, spans = candidates[position[0]]
        start, end = spans[position[1]]
        return len(query_terms & set(_tokenizer.tokenize(text[start:end])))

    best_piece, best = max(flat, key=lambda pos: (overlap(pos), -flat.index(pos)))
    text, spans = candidates[best_piece]
    start, end = spans[best]
    j = best + 1
    while j < len(spans) and spans[j][1] - start <= max_chars:
        end = spans[j][1]
        j += 1
    excerpt = text[start:end]
    if len(excerpt) > max_chars:
        cut = excerpt[:max_chars].rsplit(" ", 1)[0]
        excerpt = f"{cut}…"
    return excerpt


def _claims_by_marker(answer: str) -> dict[int, list[str]]:
    """Map each cited marker to the sentence(s) that cite it.

    A sentence consisting only of markers (``"... by default. [3]"``) is attributed to the
    preceding sentence.
    """
    claims: dict[int, list[str]] = {}
    previous = ""
    for start, end in sentence_spans(answer, 0, len(answer)):
        sentence = answer[start:end]
        content = _MARKER_GROUP_RE.sub("", sentence).strip()
        has_words = re.search(r"\w", content) is not None
        for marker in extract_markers(sentence):
            claims.setdefault(marker, []).append(content if has_words else previous)
        if has_words:
            previous = content
    return claims


def lexical_support(claim: str, evidence: str) -> float | None:
    """Fraction of the claim's content terms that occur in the evidence (``None`` if no terms).

    A cheap, deterministic consistency signal: a low value suggests the cited source may not
    contain what the sentence states. It is not an entailment check and not a probability.
    """
    terms = {
        t
        for t in _tokenizer.tokenize(claim)
        if t not in ENGLISH_STOPWORDS and (len(t) > 1 or t.isdigit())
    }
    if not terms:
        return None
    return round(len(terms & set(_tokenizer.tokenize(evidence))) / len(terms), 4)


def check_grounding(
    answer: str,
    context: AssembledContext,
    query: str,
    *,
    entailment: EntailmentScorer | None = None,
    threshold: float = 0.5,
    enforce: bool = False,
) -> GroundingCheck:
    """Validate the answer's citation markers against the context and score their support.

    With an ``entailment`` scorer each citation also gets the probability that its source entails
    the sentences citing it; with ``enforce``, an answer none of whose citations is entailed is
    marked unsupported.
    """
    if is_abstention(answer):
        return GroundingCheck(
            AnswerStatus.ABSTAINED, (), (), "the model reported insufficient evidence"
        )
    if not _MARKER_GROUP_RE.sub("", answer).strip(" \t\n.,;:-*_`\"'"):
        # Small models sometimes reply with citation markers only; that is not an answer.
        return GroundingCheck(AnswerStatus.ABSTAINED, (), (), "the model returned no answer text")
    citations: list[Citation] = []
    invalid: list[int] = []
    claims = _claims_by_marker(answer)
    markers = extract_markers(answer)
    entailment_scores = (
        _entailment_by_marker(entailment, context, claims, markers) if entailment else {}
    )
    for marker in markers:
        item = context.by_marker(marker)
        if item is None:
            invalid.append(marker)
            continue
        meta = item.chunk.metadata
        evidence = f"{meta.document_title}\n{item.text}"
        scores = [
            s
            for s in (lexical_support(c, evidence) for c in claims.get(marker, []))
            if s is not None
        ]
        entailed, contradicted = entailment_scores.get(marker, (None, None))
        citations.append(
            Citation(
                marker=marker,
                document_id=meta.document_id,
                document_title=meta.document_title,
                chunk_id=item.chunk.id,
                source_uri=meta.source_uri,
                location=meta.location,
                excerpt=select_excerpt(item, query),
                retrieval_rank=item.retrieval_rank,
                retrieval_score=item.retrieval_score,
                score_kind=item.score_kind,
                lexical_support=min(scores) if scores else None,
                entailment=entailed,
                contradiction=contradicted,
                entailed=None if entailed is None else entailed >= threshold,
            )
        )
    status = AnswerStatus.ANSWERED if citations else AnswerStatus.UNSUPPORTED
    reason = None
    if enforce and entailment is not None and citations and not any(c.entailed for c in citations):
        status = AnswerStatus.UNSUPPORTED
        reason = "no citation is entailed by its source"
    return GroundingCheck(status, tuple(citations), tuple(invalid), reason)


def _entailment_by_marker(
    scorer: EntailmentScorer,
    context: AssembledContext,
    claims: dict[int, list[str]],
    markers: list[int],
) -> dict[int, tuple[float, float]]:
    """Per marker: the lowest entailment and highest contradiction over the citing sentences."""
    pairs: list[tuple[str, str]] = []
    owners: list[int] = []
    for marker in markers:
        item = context.by_marker(marker)
        if item is None:
            continue
        premise = f"{item.chunk.metadata.document_title}\n{item.text}"
        for claim in dict.fromkeys(c for c in claims.get(marker, []) if c.strip()):
            pairs.append((premise, claim))
            owners.append(marker)
    result: dict[int, tuple[float, float]] = {}
    for marker, score in zip(owners, scorer.score(pairs), strict=True):
        low, high = result.get(marker, (1.0, 0.0))
        result[marker] = (min(low, score.entailment), max(high, score.contradiction))
    return result
