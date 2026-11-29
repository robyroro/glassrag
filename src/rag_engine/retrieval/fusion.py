"""Rank fusion for hybrid retrieval.

Both functions deduplicate by chunk ID and break ties deterministically: higher fused score, then
the best (lowest) rank achieved in any input list, then chunk ID.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from rag_engine.core.models import Candidate


def _finalize(fused: dict[str, float], best_rank: dict[str, int]) -> list[Candidate]:
    ordered = sorted(fused, key=lambda cid: (-fused[cid], best_rank[cid], cid))
    return [Candidate(chunk_id=cid, score=fused[cid], rank=i) for i, cid in enumerate(ordered, 1)]


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[Candidate]],
    *,
    k: int = 60,
    weights: Mapping[str, float] | None = None,
) -> list[Candidate]:
    """Weighted Reciprocal Rank Fusion (Cormack, Clarke & Büttcher, SIGIR 2009).

    ``score(d) = sum_i w_i / (k + rank_i(d))``. Only ranks are used, so the input score scales do
    not need to be comparable.
    """
    fused: dict[str, float] = {}
    best_rank: dict[str, int] = {}
    for name, candidates in rankings.items():
        weight = 1.0 if weights is None else weights.get(name, 1.0)
        if weight == 0:
            continue
        for candidate in candidates:
            fused[candidate.chunk_id] = fused.get(candidate.chunk_id, 0.0) + weight / (
                k + candidate.rank
            )
            best_rank[candidate.chunk_id] = min(
                best_rank.get(candidate.chunk_id, candidate.rank), candidate.rank
            )
    return _finalize(fused, best_rank)


def convex_combination(
    rankings: Mapping[str, Sequence[Candidate]],
    *,
    weights: Mapping[str, float] | None = None,
    lower_is_better: frozenset[str] = frozenset(),
) -> list[Candidate]:
    """Weighted sum of min-max normalized scores.

    Normalization is per query and per list, so scores are only comparable within one query. A
    candidate missing from a list contributes 0 for that list.
    """
    fused: dict[str, float] = {}
    best_rank: dict[str, int] = {}
    for name, candidates in rankings.items():
        weight = 1.0 if weights is None else weights.get(name, 1.0)
        if not candidates or weight == 0:
            continue
        scores = [c.score for c in candidates]
        low, high = min(scores), max(scores)
        span = high - low
        for candidate in candidates:
            norm = 1.0 if span == 0 else (candidate.score - low) / span
            if name in lower_is_better:
                norm = 1.0 - norm
            fused[candidate.chunk_id] = fused.get(candidate.chunk_id, 0.0) + weight * norm
            best_rank[candidate.chunk_id] = min(
                best_rank.get(candidate.chunk_id, candidate.rank), candidate.rank
            )
    return _finalize(fused, best_rank)
