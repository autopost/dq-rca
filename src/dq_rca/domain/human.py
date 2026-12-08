"""Human-in-the-loop messages.

The graph pauses with a ``HumanRequest`` (LangGraph ``interrupt``) and resumes with a
``HumanResponse``. The pause is durable: it survives process restarts (ADR-0001).
"""

from enum import StrEnum
from typing import Self

from pydantic import Field, JsonValue, model_validator

from dq_rca.domain._base import DomainModel


class HumanRequestKind(StrEnum):
    CONTEXT = "context"
    """HITL #1: diagnosis confidence is low; ask for context the system cannot see."""
    APPROVAL = "approval"
    """HITL #2: approve or reject a remediation plan for a severe incident."""


class HumanRequest(DomainModel):
    incident_id: str
    kind: HumanRequestKind
    question: str
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class HumanResponse(DomainModel):
    incident_id: str
    kind: HumanRequestKind
    answer: str | None = None
    """Free-text context (CONTEXT) or rejection comment (APPROVAL)."""
    approved: bool | None = None

    @model_validator(mode="after")
    def _approval_has_decision(self) -> Self:
        if self.kind is HumanRequestKind.APPROVAL and self.approved is None:
            raise ValueError("an approval response must set 'approved'")
        return self
