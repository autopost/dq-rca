"""Diagnosis: output of the Root-Cause-Diagnoser."""

from enum import StrEnum
from typing import Self

from pydantic import Field, field_validator, model_validator

from dq_rca.domain._base import DomainModel


class RootCause(StrEnum):
    UPSTREAM_SCHEMA_CHANGE = "upstream_schema_change"
    """A producer changed its schema (rename, drop, type change)."""
    UPSTREAM_OUTAGE = "upstream_outage"
    """A producer or part of it stopped delivering data."""
    UPSTREAM_DELAY = "upstream_delay"
    """Data arrives, but late."""
    SEMANTIC_CHANGE = "semantic_change"
    """Same schema, different meaning: units, encoding, enum values."""
    TRANSFORMATION_BUG = "transformation_bug"
    """Defect in a pipeline job, typically after a deploy."""
    DUPLICATE_LOAD = "duplicate_load"
    """The same data was loaded more than once."""
    UNKNOWN = "unknown"


class RuledOut(DomainModel):
    """An alternative explanation the Diagnoser rejected, and why."""

    alternative: str
    reason: str
    evidence: list[str] = Field(default_factory=list)


class Hypothesis(DomainModel):
    cause: RootCause
    statement: str
    confidence: float = Field(ge=0, le=1)
    supporting_evidence: list[str] = Field(default_factory=list)
    """Evidence ids. Must exist in the incident's evidence (grounding check)."""
    ruled_out: list[RuledOut] = Field(default_factory=list)

    @model_validator(mode="after")
    def _known_cause_needs_evidence(self) -> Self:
        if self.cause is not RootCause.UNKNOWN and not self.supporting_evidence:
            raise ValueError(f"hypothesis {self.cause.value!r} cites no evidence")
        return self

    def cited_evidence(self) -> set[str]:
        cited = set(self.supporting_evidence)
        for alternative in self.ruled_out:
            cited.update(alternative.evidence)
        return cited


class Diagnosis(DomainModel):
    incident_id: str
    hypotheses: list[Hypothesis] = Field(min_length=1)
    """Ranked by confidence, highest first. Sorted on construction."""
    open_questions: list[str] = Field(default_factory=list)

    @field_validator("hypotheses")
    @classmethod
    def _rank_by_confidence(cls, hypotheses: list[Hypothesis]) -> list[Hypothesis]:
        return sorted(hypotheses, key=lambda h: h.confidence, reverse=True)

    @property
    def primary(self) -> Hypothesis:
        return self.hypotheses[0]

    def cited_evidence(self) -> set[str]:
        """All evidence ids cited anywhere in the diagnosis; input to the grounding check."""
        return set().union(*(hypothesis.cited_evidence() for hypothesis in self.hypotheses))
