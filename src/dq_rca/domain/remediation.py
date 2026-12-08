"""Remediation plan: output of the Remediation-Proposer.

DQ-RCA proposes and never applies (ADR-0013). A plan is structured as containment
(stop the damage spreading), correction (fix data and cause) and prevention (make
recurrence detectable or impossible).
"""

from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from dq_rca.domain._base import DomainModel


class RemediationPhase(StrEnum):
    CONTAINMENT = "containment"
    CORRECTION = "correction"
    PREVENTION = "prevention"


class ActionKind(StrEnum):
    SQL = "sql"
    BACKFILL = "backfill"
    CONFIG = "config"
    CHECK = "check"
    """New or tightened data-quality check or contract."""
    ALERT = "alert"
    ESCALATION = "escalation"
    """Hand over to the owning team when DQ-RCA cannot propose a safe fix."""


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RemediationAction(DomainModel):
    phase: RemediationPhase
    kind: ActionKind
    title: str
    target_dataset: str | None = None
    artifact: str
    """The proposed change itself: SQL, YAML, or instructions for an escalation."""
    rationale: str
    risk: Risk
    reversible: bool


class RemediationPlan(DomainModel):
    incident_id: str
    summary: str
    actions: list[RemediationAction] = Field(min_length=1)

    @model_validator(mode="after")
    def _corrects_or_escalates(self) -> Self:
        if not any(
            action.phase is RemediationPhase.CORRECTION or action.kind is ActionKind.ESCALATION
            for action in self.actions
        ):
            raise ValueError("plan must contain a correction or an escalation")
        return self

    def actions_in(self, phase: RemediationPhase) -> list[RemediationAction]:
        return [action for action in self.actions if action.phase is phase]

    def sql_actions(self) -> list[RemediationAction]:
        """Actions whose artifact is SQL; each is validated with EXPLAIN before approval."""
        return [a for a in self.actions if a.kind in (ActionKind.SQL, ActionKind.BACKFILL)]
