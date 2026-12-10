"""Paired significance tests for per-query metrics.

Two systems evaluated on the same queries give two paired lists of scores. The quantities
reported are the mean difference ``b - a``, a percentile bootstrap interval for it, and a
two-sided paired randomization (sign-flip) p-value. Both resampling procedures are seeded, so a
report is reproducible bit for bit. ``holm`` adjusts a family of p-values for multiple
comparisons (Holm–Bonferroni, controls the family-wise error rate).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

RESAMPLES = 10_000


@dataclass(frozen=True)
class PairedComparison:
    n: int
    mean_a: float
    mean_b: float
    difference: float
    ci_low: float
    ci_high: float
    p_value: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "n": self.n,
            "mean_a": round(self.mean_a, 6),
            "mean_b": round(self.mean_b, 6),
            "difference": round(self.difference, 6),
            "ci_low": round(self.ci_low, 6),
            "ci_high": round(self.ci_high, 6),
            "p_value": round(self.p_value, 6),
        }


def _differences(a: Sequence[float], b: Sequence[float]) -> np.ndarray:
    if len(a) != len(b):
        raise ValueError("paired samples must have the same length")
    if not a:
        raise ValueError("paired samples must not be empty")
    return np.asarray(b, dtype=np.float64) - np.asarray(a, dtype=np.float64)


def paired_bootstrap_ci(
    a: Sequence[float],
    b: Sequence[float],
    *,
    resamples: int = RESAMPLES,
    confidence: float = 0.95,
    seed: int = 13,
) -> tuple[float, float]:
    """Percentile bootstrap interval for the mean of ``b - a`` (queries resampled in pairs)."""
    diffs = _differences(a, b)
    rng = np.random.default_rng(seed)
    means = np.empty(resamples, dtype=np.float64)
    n = len(diffs)
    chunk = max(1, 2_000_000 // n)
    for start in range(0, resamples, chunk):
        stop = min(start + chunk, resamples)
        picks = rng.integers(0, n, size=(stop - start, n))
        means[start:stop] = diffs[picks].mean(axis=1)
    tail = (1.0 - confidence) / 2.0
    low, high = np.quantile(means, [tail, 1.0 - tail])
    return float(low), float(high)


def paired_randomization_p(
    a: Sequence[float], b: Sequence[float], *, resamples: int = RESAMPLES, seed: int = 13
) -> float:
    """Two-sided p-value of a paired sign-flip test on the mean difference.

    Under the null hypothesis the two systems are exchangeable per query, so each difference is
    equally likely to have either sign. ``p = (count + 1) / (resamples + 1)``, where ``count`` is
    the number of sign assignments whose absolute mean is at least the observed one; it is never
    zero.
    """
    diffs = _differences(a, b)
    observed = abs(float(diffs.mean()))
    if not np.any(diffs):
        return 1.0
    rng = np.random.default_rng(seed)
    n = len(diffs)
    count = 0
    chunk = max(1, 2_000_000 // n)
    tolerance = 1e-12
    for start in range(0, resamples, chunk):
        size = min(chunk, resamples - start)
        signs = rng.integers(0, 2, size=(size, n), dtype=np.int8) * 2 - 1
        means = np.abs((signs * diffs).mean(axis=1))
        count += int(np.count_nonzero(means >= observed - tolerance))
    return (count + 1) / (resamples + 1)


def compare_paired(
    a: Sequence[float], b: Sequence[float], *, resamples: int = RESAMPLES, seed: int = 13
) -> PairedComparison:
    diffs = _differences(a, b)
    low, high = paired_bootstrap_ci(a, b, resamples=resamples, seed=seed)
    return PairedComparison(
        n=len(diffs),
        mean_a=float(np.mean(a)),
        mean_b=float(np.mean(b)),
        difference=float(diffs.mean()),
        ci_low=low,
        ci_high=high,
        p_value=paired_randomization_p(a, b, resamples=resamples, seed=seed),
    )


def holm(p_values: Sequence[float]) -> list[float]:
    """Holm–Bonferroni adjusted p-values, in the input order (monotone, capped at 1)."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p_values[index]))
        adjusted[index] = running
    return adjusted
