"""Evidence: facts that diagnosis hypotheses must cite.

Every piece of context given to or retrieved by the Diagnoser becomes an ``Evidence``
with a stable id. The grounding check accepts a hypothesis only if every id it cites
exists in the evidence collected for that incident (ADR-0003).
"""

from enum import StrEnum

from pydantic import Field, JsonValue

from dq_rca.domain._base import DomainModel


class EvidenceSource(StrEnum):
    FINDING = "finding"
    LINEAGE = "lineage"
    RUN = "run"
    CHANGE_LOG = "change_log"
    PROFILE_HISTORY = "profile_history"
    SAMPLE = "sample"
    CATALOG = "catalog"
    HUMAN = "human"
    """Answer given by a human at HITL #1."""


class Evidence(DomainModel):
    evidence_id: str = Field(pattern=r"^[a-z_]+:\S+$")
    """Stable, human-readable id such as ``chg:42`` or ``run:b31:schema``."""
    source: EvidenceSource
    summary: str
    payload: dict[str, JsonValue] = Field(default_factory=dict)
