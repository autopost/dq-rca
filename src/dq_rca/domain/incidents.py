"""Incidents: output of the Anomaly-Classifier, the unit of diagnosis.

An incident groups findings that share one probable origin. Classification is
deterministic (ADR-0002): severity drives routing and HITL gates, so it must be
reproducible.
"""

from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from dq_rca.domain._base import DomainModel
from dq_rca.domain.catalog import Tier
from dq_rca.domain.findings import CheckKind, Finding


class Severity(StrEnum):
    SEV1 = "sev1"
    SEV2 = "sev2"
    SEV3 = "sev3"
    SEV4 = "sev4"

    @property
    def rank(self) -> int:
        """Numeric rank; lower is more severe."""
        return int(self.value.removeprefix("sev"))


class IntegrationLevel(StrEnum):
    """How much of the host platform DQ-RCA is connected to (docs/integration.md)."""

    L0 = "L0"
    """Warehouse profiles and catalog only."""
    L1 = "L1"
    """Plus run events and lineage."""
    L2 = "L2"
    """Plus change events."""
    L3 = "L3"
    """Plus chat/ticketing sinks and interactive HITL."""

    @property
    def has_lineage(self) -> bool:
        return self is not IntegrationLevel.L0

    @property
    def has_change_events(self) -> bool:
        return self in (IntegrationLevel.L2, IntegrationLevel.L3)


class Incident(DomainModel):
    incident_id: str
    batch_id: str
    integration_level: IntegrationLevel
    findings: list[Finding] = Field(min_length=1)
    origin_dataset: str
    """Most upstream dataset among the correlated findings."""
    anomaly_type: CheckKind
    severity: Severity
    effective_tier: Tier
    """Declared tier at L0; most critical tier over the blast radius at L1+."""
    blast_radius: list[str] = Field(default_factory=list)
    """Downstream datasets of the origin. Empty without lineage."""
    severity_rationale: str
    possibly_related: list[str] = Field(default_factory=list)
    """L0 only: incidents in the same window that could not be correlated without lineage."""
    ongoing_batches: list[str] = Field(default_factory=list)
    """Later batches in which the same anomaly persisted; attached instead of opening new
    incidents (ADR-0018)."""
    revision: int = 0
    """Incremented when late data re-classifies the incident's own batch and changes the
    origin's findings; the incident is then investigated again (ADR-0022)."""

    @model_validator(mode="after")
    def _origin_has_a_finding(self) -> Self:
        if self.origin_dataset not in {finding.dataset for finding in self.findings}:
            raise ValueError(f"origin {self.origin_dataset!r} has no finding in this incident")
        return self

    @property
    def affected_datasets(self) -> set[str]:
        return {finding.dataset for finding in self.findings}
