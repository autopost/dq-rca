"""Statistical profiles: the only view of observed data that DQ-RCA works with.

Profiles are computed inside the warehouse by aggregate queries (ADR-0012). Detection
compares a profile with the history of previous profiles; it never scans rows.
"""

import hashlib
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Self

from pydantic import Field, model_validator

from dq_rca.domain._base import DomainModel


class BatchRef(DomainModel):
    """Identifies one batch of a dataset.

    With run events (L1+) ``batch_id`` comes from the pipeline. Without them (L0) it is
    derived from a time window declared in the catalog, and the window bounds are set.
    """

    batch_id: str
    window_start: datetime | None = None
    window_end: datetime | None = None


class ColumnSchema(DomainModel):
    name: str
    data_type: str
    nullable: bool = True


def schema_fingerprint(columns: Iterable[ColumnSchema]) -> str:
    """Order-independent fingerprint of column names and types.

    Shared by profiling and by run events (``DatasetIO.schema_hash``), so both sides
    detect the same drift. Nullability is deliberately excluded: it is checked through
    null rates, not through schema identity.
    """
    canonical = "|".join(
        f"{column.name}:{column.data_type}" for column in sorted(columns, key=lambda c: c.name)
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class ColumnProfile(DomainModel):
    """Aggregate statistics of one column in one batch. Numeric stats are ``None`` for
    non-numeric columns."""

    name: str
    null_rate: float = Field(ge=0, le=1)
    distinct_count: int | None = Field(default=None, ge=0)
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    p05: float | None = None
    p50: float | None = None
    p95: float | None = None
    top_values: dict[str, float] | None = None
    """Shares of the most frequent values among non-null rows, for low-cardinality text
    columns; ``None`` when not profiled. Drives distribution checks (ADR-0018)."""


class DatasetProfile(DomainModel):
    dataset: str
    batch: BatchRef
    profiled_at: datetime
    row_count: int = Field(ge=0)
    latest_record_at: datetime | None = None
    """Latest value of the dataset's time column, over the whole dataset."""
    freshness_lag: timedelta | None = None
    """How late the batch arrived. L1: from the batch's first run to the first run that
    produced this dataset. L0: from ``latest_record_at`` to the time of profiling. Set
    by the Monitor, not by the warehouse."""
    columns: list[ColumnSchema]
    column_profiles: dict[str, ColumnProfile] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _profiles_match_columns(self) -> Self:
        unknown = set(self.column_profiles) - {column.name for column in self.columns}
        if unknown:
            raise ValueError(f"profiles for columns not in schema: {sorted(unknown)}")
        return self

    @property
    def schema_hash(self) -> str:
        return schema_fingerprint(self.columns)
