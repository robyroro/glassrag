from __future__ import annotations

import pytest

from rag_engine.evaluation.significance import (
    compare_paired,
    holm,
    paired_bootstrap_ci,
    paired_randomization_p,
)


def test_identical_systems_have_no_difference() -> None:
    scores = [0.1, 0.5, 0.9, 0.0, 1.0]
    result = compare_paired(scores, scores)
    assert result.difference == 0.0
    assert (result.ci_low, result.ci_high) == (0.0, 0.0)
    assert result.p_value == 1.0


def test_constant_shift_has_a_degenerate_interval_and_small_p() -> None:
    a = [i / 100 for i in range(60)]
    b = [x + 0.1 for x in a]
    low, high = paired_bootstrap_ci(a, b)
    assert low == pytest.approx(0.1) and high == pytest.approx(0.1)
    # every sign flip but the observed (and its mirror) gives a smaller absolute mean
    assert paired_randomization_p(a, b) == pytest.approx(1 / 10_001, abs=1e-9)


def test_noise_is_not_significant_and_results_are_seeded() -> None:
    a = [0.2, 0.8, 0.4, 0.6, 0.5, 0.7, 0.3, 0.9]
    b = [0.3, 0.7, 0.5, 0.5, 0.4, 0.8, 0.2, 0.9]
    first = compare_paired(a, b, seed=7)
    assert first == compare_paired(a, b, seed=7)
    assert first.p_value > 0.5
    assert first.ci_low < 0 < first.ci_high
    assert first.n == 8 and first.mean_a == pytest.approx(0.55)


def test_direction_of_the_difference() -> None:
    a = [0.0] * 30
    b = [1.0] * 25 + [0.0] * 5
    result = compare_paired(a, b)
    assert result.difference == pytest.approx(25 / 30)
    assert result.ci_low > 0.6
    assert result.p_value < 0.001


def test_invalid_samples() -> None:
    with pytest.raises(ValueError, match="same length"):
        compare_paired([0.1], [0.1, 0.2])
    with pytest.raises(ValueError, match="empty"):
        compare_paired([], [])


def test_holm_adjustment() -> None:
    assert holm([]) == []
    assert holm([0.01, 0.04, 0.03, 0.5]) == pytest.approx([0.04, 0.09, 0.09, 0.5])
    adjusted = holm([0.2, 0.001, 0.6])
    assert adjusted == pytest.approx([0.4, 0.003, 0.6])
    assert holm([0.9, 0.8]) == [1.0, 1.0]
