"""Declared metadata: what the data platform is *intended* to look like.

The catalog holds owners, criticality tiers and data contracts. It is versioned with the
code and reviewed like code. Observed metadata (runs, lineage, changes) lives elsewhere;
see ``domain.runs`` and ADR-0008.

Declaration is optional per dataset: an undeclared dataset gets the catalog defaults and is
still monitored by learned checks (ADR-0015). Only consumer-facing datasets need a tier;
upstream datasets inherit criticality through the effective tier.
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


class DatasetDefaults(DomainModel):
    """Spec applied to datasets that are observed but not declared (ADR-0015)."""

    owner: str = "unassigned"
    tier: Tier = Tier.TIER_3
    batch: BatchSpec | None = BatchSpec(time_column="loaded_at", grain="1h")


class Catalog(DomainModel):
    defaults: DatasetDefaults = Field(default_factory=DatasetDefaults)
    datasets: dict[str, DatasetSpec] = Field(default_factory=dict)

    def is_declared(self, dataset: str) -> bool:
        return dataset in self.datasets

    def spec(self, dataset: str) -> DatasetSpec:
        """Declared spec, or one built from the defaults: no contract, learned checks only."""
        declared = self.datasets.get(dataset)
        if declared is not None:
            return declared
        return DatasetSpec(
            owner=self.defaults.owner, tier=self.defaults.tier, batch=self.defaults.batch
        )

    def tables(self) -> Iterator[str]:
        """Names of declared profiled datasets. Undeclared ones are discovered from the
        warehouse or from run events, not listed here."""
        return (name for name, spec in self.datasets.items() if spec.kind is DatasetKind.TABLE)
