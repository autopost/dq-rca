import pytest

from dq_rca.detection.stats import median_shares, robust_baseline, total_variation


def test_robust_baseline_ignores_a_contaminating_outlier() -> None:
    baseline = robust_baseline([10, 11, 9, 10, 12, 10, 1000])
    assert baseline.median == 10
    assert baseline.scale == pytest.approx(1.4826)


def test_floor_prevents_division_by_zero_for_constant_metrics() -> None:
    baseline = robust_baseline([0.0] * 10, absolute_floor=0.005)
    assert baseline.scale == 0.005
    assert baseline.z(0.01) == pytest.approx(2.0)


def test_relative_floor_scales_with_the_median() -> None:
    assert robust_baseline([600.0] * 10, relative_floor=0.01).scale == pytest.approx(6.0)


def test_total_variation() -> None:
    assert total_variation({"a": 0.5, "b": 0.5}, {"a": 0.5, "b": 0.5}) == 0
    assert total_variation({"a": 1.0}, {"b": 1.0}) == 1
    assert total_variation({"a": 0.6, "b": 0.4}, {"a": 0.4, "b": 0.6}) == pytest.approx(0.2)


def test_median_shares_count_missing_values_as_zero() -> None:
    shares = median_shares([{"a": 0.5, "b": 0.5}, {"a": 1.0}, {"a": 0.4, "b": 0.6}])
    assert shares == {"a": 0.5, "b": 0.5}
