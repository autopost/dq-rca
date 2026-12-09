"""Findings: output of the Monitor, one per violated check."""

from enum import StrEnum

from pydantic import Field

from dq_rca.domain._base import DomainModel


class CheckKind(StrEnum):
    SCHEMA_DRIFT = "schema_drift"
    NULL_RATE = "null_rate"
    RANGE = "range"
    """Value outside a declared min/max."""
    OUTLIER = "outlier"
    """Statistic far from its learned baseline."""
    UNIQUENESS = "uniqueness"
    """Duplicate values in a column declared unique."""
    DISTRIBUTION = "distribution"
    """Mix of categorical values shifted from its learned baseline."""
    VOLUME = "volume"
    FRESHNESS = "freshness"
    """Data arrived late, or has not arrived by the batch watermark."""


class RuleSource(StrEnum):
    DECLARED = "declared"
    """Rule comes from a data contract in the catalog."""
    LEARNED = "learned"
    """Rule comes from the rolling baseline of previous profiles."""


class Band(DomainModel):
    """Expected range of a metric. An open bound is ``None``."""

    lower: float | None = None
    upper: float | None = None


class Finding(DomainModel):
    finding_id: str
    dataset: str
    column: str | None = None
    batch_id: str
    check: CheckKind
    rule_source: RuleSource
    observed: float | str
    expected: Band | str
    score: float = Field(ge=0)
    """Normalized deviation: robust z-score for learned rules, relative violation for
    declared ones. Comparable across checks; used for severity."""
    detail: str
