"""Detection thresholds (ADR-0018).

Defaults are tuned on seeds 100-109, which are disjoint from the evaluation seeds
(1-3), so the reported results are not measured on the data the thresholds were
fitted to.
"""

from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field


class DetectionConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_window: int = Field(default=20, ge=1)
    """Number of previous profiles in a learned baseline."""
    min_history: int = Field(default=8, ge=1)
    """Learned checks start once this many previous profiles exist (cold start)."""
    z_threshold: float = Field(default=5.0, gt=0)
    """Robust z-score at or above which a learned check fires."""

    # Floors on the robust scale (1.4826 * MAD). Without them a metric that never
    # varies (a null rate that is always 0) makes any change infinitely anomalous.
    volume_relative_floor: float = Field(default=0.03, ge=0)
    """Minimum scale of the row count, as a share of the baseline median."""
    stat_relative_floors: dict[str, float] = Field(
        default_factory=lambda: {"mean": 0.05, "p50": 0.05, "p95": 0.10}
    )
    """Minimum scale of numeric column statistics, as a share of the baseline median.
    A sample median of a few hundred skewed values varies by several percent per batch,
    a tail quantile by more, and a MAD over a short history underestimates both."""
    null_rate_floor: float = Field(default=0.005, ge=0)
    lag_floor: timedelta = timedelta(minutes=5)
    distribution_floor: float = Field(default=0.015, ge=0)
    """Minimum scale of the total variation distance between value mixes."""

    min_rows_for_column_stats: int = Field(default=50, ge=1)
    """Below this many rows per batch, quantiles and null rates are noise (a mart with one
    row per country); only volume, freshness, schema and mean checks run."""

    schema_drift_score: float = Field(default=10.0, gt=0)
    """Score of a schema change: structural, so not measured on a statistical scale."""
