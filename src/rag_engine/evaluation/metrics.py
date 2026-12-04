"""Deterministic evaluation metrics.

Retrieval metrics take a ranked list of document IDs and graded relevance judgments
(``{doc_id: grade}``, grade > 0 means relevant). Answer metrics follow the SQuAD normalization
(lowercase, strip punctuation and English articles, collapse whitespace).

No metric here uses a model as a judge.
"""

from __future__ import annotations

import math
import re
import string
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence


def _relevant(qrels: Mapping[str, int]) -> set[str]:
    return {doc for doc, grade in qrels.items() if grade > 0}


def recall_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    relevant = _relevant(qrels)
    if not relevant:
        return 0.0
    return len(relevant & set(ranked[:k])) / len(relevant)


def precision_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    """Fraction of the top ``k`` positions holding a relevant document (denominator is ``k``)."""
    relevant = _relevant(qrels)
    return sum(1 for doc in ranked[:k] if doc in relevant) / k


def reciprocal_rank_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    relevant = _relevant(qrels)
    for position, doc in enumerate(ranked[:k], start=1):
        if doc in relevant:
            return 1.0 / position
    return 0.0


def hit_rate_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    relevant = _relevant(qrels)
    return 1.0 if any(doc in relevant for doc in ranked[:k]) else 0.0


def ndcg_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    """nDCG with exponential gain ``2^grade - 1`` and ``log2(position + 1)`` discount."""

    def dcg(grades: Sequence[int]) -> float:
        return sum((math.pow(2, g) - 1) / math.log2(i + 2) for i, g in enumerate(grades))

    ideal = dcg(sorted((g for g in qrels.values() if g > 0), reverse=True)[:k])
    if ideal == 0:
        return 0.0
    return dcg([qrels.get(doc, 0) for doc in ranked[:k]]) / ideal


def complete_at_k(ranked: Sequence[str], qrels: Mapping[str, int], k: int) -> float:
    """1 if every relevant document is in the top ``k`` (multi-hop: all supporting passages)."""
    relevant = _relevant(qrels)
    return 1.0 if relevant and relevant <= set(ranked[:k]) else 0.0


RETRIEVAL_METRICS = {
    "recall": recall_at_k,
    "precision": precision_at_k,
    "mrr": reciprocal_rank_at_k,
    "ndcg": ndcg_at_k,
    "hit_rate": hit_rate_at_k,
}


def retrieval_metrics(
    ranked: Sequence[str], qrels: Mapping[str, int], ks: Sequence[int]
) -> dict[str, float]:
    return {
        f"{name}@{k}": fn(ranked, qrels, k) for k in ks for name, fn in RETRIEVAL_METRICS.items()
    }


_ARTICLES = re.compile(r"\b(a|an|the)\b")
_PUNCTUATION = set(string.punctuation) | {"‘", "’", "“", "”", "«", "»"}


def normalize_answer(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = "".join(" " if ch in _PUNCTUATION else ch for ch in text)
    text = _ARTICLES.sub(" ", text)
    return " ".join(text.split())


def exact_match(prediction: str, references: Sequence[str]) -> float:
    pred = normalize_answer(prediction)
    return max((1.0 if pred == normalize_answer(r) else 0.0 for r in references), default=0.0)


def token_f1(prediction: str, references: Sequence[str]) -> float:
    pred_tokens = normalize_answer(prediction).split()

    def f1(reference: str) -> float:
        ref_tokens = normalize_answer(reference).split()
        common = Counter(pred_tokens) & Counter(ref_tokens)
        overlap = sum(common.values())
        if not pred_tokens or not ref_tokens:
            return float(pred_tokens == ref_tokens)
        if overlap == 0:
            return 0.0
        precision = overlap / len(pred_tokens)
        recall = overlap / len(ref_tokens)
        return 2 * precision * recall / (precision + recall)

    return max((f1(r) for r in references), default=0.0)


def answer_contains(prediction: str, references: Sequence[str]) -> float:
    """1.0 if any normalized reference appears inside the normalized prediction.

    Useful for generative answers, which are rarely exact matches of short reference answers.
    """
    pred = f" {normalize_answer(prediction)} "
    return max(
        (1.0 if f" {normalize_answer(r)} " in pred else 0.0 for r in references), default=0.0
    )


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile, ``q`` in [0, 100]."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100.0
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def latency_summary(values: Sequence[float]) -> dict[str, float]:
    """Mean, p50, p95 and max of latencies in milliseconds; empty when there are none."""
    if not values:
        return {}
    return {
        "mean_ms": round(sum(values) / len(values), 3),
        "p50_ms": round(percentile(values, 50), 3),
        "p95_ms": round(percentile(values, 95), 3),
        "max_ms": round(max(values), 3),
    }
