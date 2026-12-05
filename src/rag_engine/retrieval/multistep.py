"""Multi-step retrieval: the generation model writes follow-up search queries.

A question that needs two facts no single passage holds ("Which country is the director of film
X from?") is answered by two passages, and the second one shares few words with the question.
Retrieval runs in rounds:

1. the first round retrieves with the question, exactly as single-step retrieval does;
2. before each further round, the model reads the question and the passages found so far and
   replies with one short search query for the most important missing fact, or ``NONE``;
3. it stops at ``max_steps`` rounds, on ``NONE``, on an empty or unusable reply, on a query it
   already ran, or when the model call fails (the rounds done so far are kept, with a warning).

The rounds' rankings are fused with reciprocal rank fusion, so the best passages of every round
reach the top, and the result is cut to ``top_k`` like single-step retrieval. When the model
stops before a second round, the first round's result is returned unchanged.

Passages are retrieved content and could steer the follow-up query; the query only searches the
same collection under the same filters and access groups, so the worst case is a useless round.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from rag_engine.config import MultiStepSettings
from rag_engine.core.errors import ProviderError
from rag_engine.core.models import (
    Candidate,
    ChatMessage,
    GenerationResult,
    RetrievalRequest,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
)

MAX_FOLLOW_UP_CHARS = 200
SCORE_KIND = "merged_rounds"

SYSTEM_PROMPT = (
    "You plan searches for a question-answering system. You never answer the question yourself."
)

_THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)
_PREFIX_RE = re.compile(
    r"^(?:(?:follow[- ]up|next|new|search)\s+)?(?:search\s+)?(?:query|search)\s*[:\-]\s*",
    re.IGNORECASE,
)
_NONE_RE = re.compile(r"^none\b", re.IGNORECASE)
# An all-caps NONE after a query ("origin NONE", "query. NONE", "query (NONE)"): models sometimes
# append the stop word to a real query. Case-sensitive, so "None of the Above" stays in a query.
_TRAILING_NONE_RE = re.compile(r"(?<=\S)[\s\-–—,;:(\[]*\bNONE\b[\s)\].!]*$")


@dataclass(frozen=True)
class FollowUp:
    """A parsed model reply: the query to run, or ``None`` with the reason to stop."""

    query: str | None
    reason: str  # "query", "none", "empty" or "unusable"


def parse_follow_up(text: str, *, max_chars: int = MAX_FOLLOW_UP_CHARS) -> FollowUp:
    """The search query in a model reply (its first non-empty line), or why there is none."""
    text = _THINK_RE.sub("", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return FollowUp(None, "empty")
    line = lines[0].strip("*_ ")
    line = _PREFIX_RE.sub("", line).strip()
    previous = None
    while line != previous:  # quotes and punctuation in any order: '"query".' or "'query?'"
        previous = line
        line = _TRAILING_NONE_RE.sub("", line)
        line = line.strip("\"'`*“”‘’ ").rstrip(".?!;:,").strip()
    if _NONE_RE.match(line):
        return FollowUp(None, "none")
    if not line:
        return FollowUp(None, "empty")
    if len(line) > max_chars:
        return FollowUp(None, "unusable")
    return FollowUp(line, "query")


def _normalized(query: str) -> str:
    return " ".join(query.casefold().split()).strip(" ?.!")


def _clip(text: str, words: int) -> str:
    parts = text.split()
    return " ".join(parts) if len(parts) <= words else " ".join(parts[:words]) + " ..."


def follow_up_messages(
    question: str, passages: Sequence[RetrievedChunk], *, passage_words: int
) -> list[ChatMessage]:
    """The prompt that asks for the next search query."""
    shown = "\n".join(
        f"[{number}] {hit.chunk.metadata.document_title or 'Untitled'}: "
        f"{_clip(hit.chunk.text, passage_words)}"
        for number, hit in enumerate(passages, start=1)
    )
    user = (
        f"Question: {question}\n\n"
        f"Passages found so far:\n{shown or '(none)'}\n\n"
        "This question needs two facts that are usually in two different passages. Which fact "
        "needed to answer it is not stated in the passages above? Write a short search query "
        "(at most 12 words) that would find it, naming the person, place or work it is about. "
        "Reply with the query only. If every needed fact is already stated, reply NONE."
    )
    return [
        ChatMessage(role="system", content=SYSTEM_PROMPT),
        ChatMessage(role="user", content=user),
    ]


def interleave(rounds: Sequence[Sequence[RetrievedChunk]], limit: int) -> list[RetrievedChunk]:
    """Up to ``limit`` distinct hits: each round's best first, then each round's second, ..."""
    chosen: list[RetrievedChunk] = []
    seen: set[str] = set()
    depth = max((len(hits) for hits in rounds), default=0)
    for position in range(depth):
        for hits in rounds:
            if position < len(hits) and hits[position].chunk.id not in seen:
                seen.add(hits[position].chunk.id)
                chosen.append(hits[position])
                if len(chosen) >= limit:
                    return chosen
    return chosen


def quota_merge(
    rounds: Sequence[Sequence[RetrievedChunk]], *, follow_up_k: int, limit: int
) -> list[RetrievedChunk]:
    """The first round's hits with the top ``follow_up_k`` hits of each later round placed in.

    Rounds take turns position by position (the first round's best, then each follow-up's best,
    then the first round's second, ...), so each follow-up's top hits are guaranteed a place and
    the first round fills the rest. A follow-up hit the first round already has keeps its slot.
    """
    if not rounds:
        return []
    return interleave([rounds[0], *(hits[:follow_up_k] for hits in rounds[1:])], limit)


def fuse_rounds(rankings: Sequence[Sequence[str]], *, k: int) -> list[tuple[str, float]]:
    """Reciprocal rank fusion of the rounds' rankings; ties keep round, then rank order."""
    scores: dict[str, float] = {}
    first_seen: dict[str, tuple[int, int]] = {}
    for round_number, ranking in enumerate(rankings):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
            first_seen.setdefault(chunk_id, (round_number, rank))
    return sorted(scores.items(), key=lambda item: (-item[1], first_seen[item[0]]))


@dataclass(frozen=True)
class _Round:
    query: str
    result: RetrievalResult
    retrieval_ms: float
    generation_ms: float | None


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 3)


class MultiStepRetriever:
    """Runs retrieval rounds through ``retrieve`` and asks ``ask`` for follow-up queries."""

    def __init__(
        self,
        *,
        retrieve: Callable[[RetrievalRequest], RetrievalResult],
        ask: Callable[[list[ChatMessage]], GenerationResult],
        settings: MultiStepSettings,
        rrf_k: int,
    ) -> None:
        self._retrieve = retrieve
        self._ask = ask
        self._settings = settings
        self._rrf_k = rrf_k

    def run(self, request: RetrievalRequest, *, top_k: int) -> RetrievalResult:
        started = time.perf_counter()
        settings = self._settings
        round_start = time.perf_counter()
        first = self._retrieve(request)
        rounds = [_Round(request.query, first, _ms(round_start), None)]
        warnings = list(first.trace.warnings)
        seen = {_normalized(request.query)}
        stop = "max_steps"
        while len(rounds) < settings.max_steps:
            passages = interleave([r.result.hits for r in rounds], settings.context_passages)
            if not passages:
                stop = "no_passages"
                break
            messages = follow_up_messages(
                request.query, passages, passage_words=settings.passage_words
            )
            asked = time.perf_counter()
            try:
                reply = self._ask(messages)
            except ProviderError as exc:
                warnings.append(f"multi-step retrieval stopped: generation failed ({exc.code})")
                stop = "generation_failed"
                break
            generation_ms = _ms(asked)
            follow_up = parse_follow_up(reply.text)
            if follow_up.query is None:
                stop = follow_up.reason
                break
            if _normalized(follow_up.query) in seen:
                stop = "repeated"
                break
            seen.add(_normalized(follow_up.query))
            round_start = time.perf_counter()
            result = self._retrieve(request.model_copy(update={"query": follow_up.query}))
            rounds.append(_Round(follow_up.query, result, _ms(round_start), generation_ms))
            warnings.extend(w for w in result.trace.warnings if w not in warnings)

        if len(rounds) == 1:
            hits = list(first.hits)
            candidates = [Candidate(chunk_id=h.chunk.id, score=h.score, rank=h.rank) for h in hits]
            score_kind = first.hits[0].score_kind if first.hits else SCORE_KIND
        else:
            hits, candidates = self._fuse(rounds, top_k)
            score_kind = SCORE_KIND
        stage = StageTrace(
            name="multi_step",
            latency_ms=round(_ms(started) - rounds[0].retrieval_ms, 3),
            score_kind=score_kind,
            candidates=tuple(candidates),
            detail={
                "max_steps": settings.max_steps,
                "rounds": self._round_details(rounds),
                "stop_reason": stop,
                "merge": settings.merge,
                "follow_up_k": settings.follow_up_k,
                "rrf_k": self._rrf_k,
            },
        )
        trace = RetrievalTrace(
            original_query=request.query,
            processed_query=first.trace.processed_query,
            mode=first.trace.mode,
            stages=(*first.trace.stages, stage),
            total_latency_ms=_ms(started),
            warnings=tuple(warnings),
        )
        return RetrievalResult(
            query=request.query, collection=request.collection, hits=tuple(hits), trace=trace
        )

    def _fuse(
        self, rounds: Sequence[_Round], top_k: int
    ) -> tuple[list[RetrievedChunk], list[Candidate]]:
        by_id: dict[str, tuple[int, RetrievedChunk]] = {}
        for number, r in enumerate(rounds, start=1):
            for hit in r.result.hits:
                by_id.setdefault(hit.chunk.id, (number, hit))
        if self._settings.merge == "rrf":
            fused = fuse_rounds(
                [[h.chunk.id for h in r.result.hits] for r in rounds], k=self._rrf_k
            )[:top_k]
        else:
            merged = quota_merge(
                [r.result.hits for r in rounds],
                follow_up_k=self._settings.follow_up_k,
                limit=top_k,
            )
            # Reciprocal rank as the score: the merge orders by turns, not by a model score.
            fused = [(hit.chunk.id, 1.0 / rank) for rank, hit in enumerate(merged, start=1)]
        hits: list[RetrievedChunk] = []
        candidates: list[Candidate] = []
        for rank, (chunk_id, score) in enumerate(fused, start=1):
            number, hit = by_id[chunk_id]
            hits.append(
                RetrievedChunk(
                    chunk=hit.chunk,
                    rank=rank,
                    score=score,
                    score_kind=SCORE_KIND,
                    stage_scores={**hit.stage_scores, "round": float(number)},
                )
            )
            candidates.append(Candidate(chunk_id=chunk_id, score=score, rank=rank))
        return hits, candidates

    @staticmethod
    def _round_details(rounds: Sequence[_Round]) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        seen: set[str] = set()
        for r in rounds:
            ids = [h.chunk.id for h in r.result.hits]
            details.append(
                {
                    "query": r.query,
                    "hits": len(ids),
                    "new_hits": sum(1 for i in ids if i not in seen),
                    "retrieval_ms": r.retrieval_ms,
                    "generation_ms": r.generation_ms,
                }
            )
            seen.update(ids)
        return details
