"""Query routing and adaptive retrieval depth.

Both are deterministic and need no model call.

**Routing** (``retrieval.mode = "auto"``) picks the retrieval mode per query from its surface form:

* a short query made of identifiers or quoted text ("ERR_CONN_RESET", "v1.2.3", "\"exact
  phrase\"") is a lookup: lexical retrieval matches it exactly, so it goes to ``sparse``;
* a long query (a paragraph pasted as the question, an argument, a bug report) carries enough
  context for an embedding and makes BM25 slow and noisy, so it goes to ``dense``;
* everything else goes to ``hybrid``, the default.

The thresholds were fixed before the rules were evaluated (see the experiment log), so the
evaluation is not tuned to the benchmark.

**Adaptive depth** returns fewer than ``top_k`` hits when relevance drops off: a hit is kept while
its relevance, min-max normalized over the candidate list, is at least ``adaptive_ratio`` of the
best one, and at least ``adaptive_min_k`` hits are always returned. The relevance signal is the
strongest one available: the reranker score, else the dense similarity, else the BM25 score.
Reciprocal-rank-fusion scores depend only on ranks, so they are never used as the signal.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from rag_engine.core.models import RetrievalMode

_WORD_RE = re.compile(r"\w+(?:[.\-/:']\w+)*(?:\+\+|#)?", re.UNICODE)
_QUOTED_RE = re.compile(r"\"[^\"]{2,}\"|“[^”]{2,}”|«[^»]{2,}»|`[^`]{2,}`")
# Identifier-like: mixes letters and digits, contains _ . / : between word characters, or has an
# internal capital (camelCase); version strings such as v1.2.3 match through the digits.
_IDENTIFIER_RE = re.compile(
    r"^(?=.*\d)(?=.*[^\W\d_]).+$|[_./:]|^[a-z]+[A-Z]\w*$|^[A-Z][a-z]+[A-Z]\w*$", re.UNICODE
)


@dataclass(frozen=True)
class RouteDecision:
    mode: RetrievalMode
    reason: str
    features: dict[str, Any] = field(default_factory=dict)


def query_features(query: str) -> dict[str, Any]:
    words = _WORD_RE.findall(query)
    identifiers = [w for w in words if _IDENTIFIER_RE.search(w)]
    return {
        "words": len(words),
        "identifiers": len(identifiers),
        "quoted": bool(_QUOTED_RE.search(query)),
    }


class QueryRouter:
    def __init__(self, *, lookup_max_words: int = 4, long_query_words: int = 32) -> None:
        self.lookup_max_words = lookup_max_words
        self.long_query_words = long_query_words

    def route(self, query: str) -> RouteDecision:
        features = query_features(query)
        words = features["words"]
        if words <= self.lookup_max_words and (features["identifiers"] or features["quoted"]):
            return RouteDecision(
                RetrievalMode.SPARSE, "short query with identifiers or quoted text", features
            )
        if words >= self.long_query_words:
            return RouteDecision(RetrievalMode.DENSE, "long query", features)
        return RouteDecision(RetrievalMode.HYBRID, "default", features)


def _sigmoid(x: float) -> float:
    import math

    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    z = math.exp(x)
    return z / (1.0 + z)


def relevance_signal(
    ranked_ids: Sequence[str], stage_scores: Mapping[str, Mapping[str, float]]
) -> tuple[str, list[float]] | None:
    """The relevance of each ranked candidate from the strongest stage that scored it.

    Returns the stage name and one value per candidate (higher is better), or ``None`` when no
    stage gives a usable signal (for example only rank fusion of nothing).
    """
    for stage in ("rerank", "dense", "sparse"):
        scores = stage_scores.get(stage)
        if not scores:
            continue
        if not all(cid in scores for cid in ranked_ids):
            # Dense or sparse alone may not have scored every fused candidate: missing ones get
            # the stage's lowest score, so they never raise the cut.
            floor = min(scores.values())
            values = [scores.get(cid, floor) for cid in ranked_ids]
        else:
            values = [scores[cid] for cid in ranked_ids]
        if stage == "rerank":
            values = [_sigmoid(v) for v in values]
        return stage, values
    return None


def adaptive_cut(values: Sequence[float], *, ratio: float, min_k: int, max_k: int) -> int:
    """How many of the ranked candidates to keep (``min_k <= n <= max_k``).

    Values are min-max normalized over the whole candidate list; ranked candidates are kept while
    their normalized value is at least ``ratio`` times the best normalized value among the kept
    ones' head (the first candidate after normalization is not necessarily 1 when a reranker
    reordered the list, so the comparison is to the maximum).
    """
    n = min(max_k, len(values))
    if n <= min_k:
        return n
    low, high = min(values), max(values)
    if high <= low:
        return n
    normalized = [(v - low) / (high - low) for v in values]
    best = max(normalized[:n])
    keep = min_k
    for i in range(min_k, n):
        if normalized[i] < ratio * best:
            break
        keep = i + 1
    return keep
