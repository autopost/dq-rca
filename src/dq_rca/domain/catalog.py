"""Declared metadata: what the data platform is *intended* to look like.

The catalog holds owners, criticality tiers and data contracts. It is versioned with the
code and reviewed like code. Observed metadata (runs, lineage, changes) lives elsewhere;
see ``domain.runs`` and ADR-0008.
"""

from collections.abc import Iterable, Iterator
from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, Field, model_validator

from dq_rca.domain._base import DomainModel, Duration


class Tier(StrEnum):
    """Dataset criticality declared by its owner. ``tier-1`` is the most critical."""

    TIER_1 = "tier-1"
    TIER_2 = "tier-2"
    TIER_3 = "tier-3"

    @property
    def rank(self) -> int:
        """Numeric rank; lower is more critical."""
        return int(self.value.removeprefix("tier-"))

    @classmethod
    def most_critical(cls, tiers: Iterable["Tier"]) -> "Tier":
        """Return the most critical tier. Used to derive effective tier over lineage."""
        return min(tiers, key=lambda tier: tier.rank)


class DatasetKind(StrEnum):
    SOURCE = "source"
    """External system feeding the platform; appears in lineage but is not profiled."""
    TABLE = "table"
    """Table in the observed warehouse; profiled by DQ-RCA."""


class ColumnContract(DomainModel):
    """Declared expectations for one column; the basis of declared checks."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    type: str
    nullable: bool = True
    unique: bool = False
    min_value: float | None = Field(default=None, alias="min")
    max_value: float | None = Field(default=None, alias="max")
    max_null_rate: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _check_range(self) -> Self:
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(f"min ({self.min_value}) is greater than max ({self.max_value})")
        return self


class DataContract(DomainModel):
    freshness_sla: Duration | None = None
    columns: dict[str, ColumnContract] = Field(default_factory=dict)


class BatchSpec(DomainModel):
    """How to slice a table into batches when no run events exist (integration level L0)."""

    time_column: str
    grain: Duration


class DatasetSpec(DomainModel):
    owner: str
    tier: Tier
    kind: DatasetKind = DatasetKind.TABLE
    description: str = ""
    pii: bool = False
    batch: BatchSpec | None = None
    contract: DataContract | None = None

    @model_validator(mode="after")
    def _sources_are_not_profiled(self) -> Self:
        if self.kind is DatasetKind.SOURCE and (self.batch or self.contract):
            raise ValueError("a source dataset cannot declare batch or contract")
        return self


class Catalog(DomainModel):
    datasets: dict[str, DatasetSpec]

    def spec(self, dataset: str) -> DatasetSpec:
        try:
            return self.datasets[dataset]
        except KeyError:
            raise KeyError(f"dataset {dataset!r} is not declared in the catalog") from None

    def tables(self) -> Iterator[str]:
        """Names of all profiled datasets."""
        return (name for name, spec in self.datasets.items() if spec.kind is DatasetKind.TABLE)
