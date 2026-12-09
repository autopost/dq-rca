"""Incident report: the final outcome of one incident-graph run."""

from enum import StrEnum

from pydantic import Field

from dq_rca.domain._base import DomainModel
from dq_rca.domain.diagnosis import Diagnosis
from dq_rca.domain.evidence import Evidence
from dq_rca.domain.human import HumanRequest
from dq_rca.domain.incidents import Incident
from dq_rca.domain.remediation import RemediationPlan


class IncidentStatus(StrEnum):
    PROPOSED = "proposed"
    """Diagnosis and plan ready (and approved, if approval was required)."""
    AWAITING_HUMAN = "awaiting_human"
    ESCALATED = "escalated"
    """Retry budget exhausted or plan rejected; handed to the owning team."""


class IncidentReport(DomainModel):
    incident: Incident
    status: IncidentStatus
    diagnosis: Diagnosis | None = None
    plan: RemediationPlan | None = None
    plan_approved: bool | None = None
    """``True`` or ``False`` when a human decided (HITL #2); ``None`` when approval was not
    required or not requested."""
    pending_request: HumanRequest | None = None
    """Set while the status is ``AWAITING_HUMAN``: what the human is asked."""
    evidence: list[Evidence] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    """Limitations stated explicitly, e.g. degraded mode at L0."""
