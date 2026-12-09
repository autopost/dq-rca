"""Robust statistics for learned checks: median and MAD with a floor (ADR-0018)."""

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

MAD_TO_SIGMA = 1.4826
"""Scales the MAD to the standard deviation of a normal distribution."""


@dataclass(frozen=True)
class RobustBaseline:
    median: float
    scale: float
    """1.4826 * MAD, raised to the configured floor; always positive."""

    def z(self, value: float) -> float:
        return (value - self.median) / self.scale

    def band(self, threshold: float) -> tuple[float, float]:
        return self.median - threshold * self.scale, self.median + threshold * self.scale


def robust_baseline(
    values: Sequence[float], absolute_floor: float = 0.0, relative_floor: float = 0.0
) -> RobustBaseline:
    median = statistics.median(values)
    mad = statistics.median(abs(value - median) for value in values)
    floor = max(absolute_floor, relative_floor * abs(median), 1e-9)
    return RobustBaseline(median=median, scale=max(MAD_TO_SIGMA * mad, floor))


def total_variation(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    """Total variation distance between two discrete distributions, in [0, 1]."""
    keys = p.keys() | q.keys()
    return 0.5 * sum(abs(p.get(key, 0.0) - q.get(key, 0.0)) for key in keys)


def median_shares(distributions: Sequence[Mapping[str, float]]) -> dict[str, float]:
    """Per-value median share across distributions; a value absent from one counts as 0."""
    keys = set().union(*distributions)
    return {key: statistics.median(d.get(key, 0.0) for d in distributions) for key in sorted(keys)}
