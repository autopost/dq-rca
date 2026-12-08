"""Domain contracts shared by all DQ-RCA components.

Pure Pydantic models and value objects: no I/O and no dependency on LangGraph or any
other orchestrator (ADR-0014). Everything that crosses a component boundary is defined
here.
"""

from dq_rca.domain.catalog import (
    BatchSpec,
    Catalog,
    ColumnContract,
    DataContract,
    DatasetDefaults,
    DatasetKind,
    DatasetSpec,
    Tier,
)
from dq_rca.domain.changes import ChangeEvent, ChangeKind
from dq_rca.domain.diagnosis import Diagnosis, Hypothesis, RootCause, RuledOut
from dq_rca.domain.evidence import Evidence, EvidenceSource
from dq_rca.domain.findings import Band, CheckKind, Finding, RuleSource
from dq_rca.domain.human import HumanRequest, HumanRequestKind, HumanResponse
from dq_rca.domain.incidents import Incident, IntegrationLevel, Severity
from dq_rca.domain.lineage import LineageEdge, LineageGraph
from dq_rca.domain.profiles import (
    BatchRef,
    ColumnProfile,
    ColumnSchema,
    DatasetProfile,
    schema_fingerprint,
)
from dq_rca.domain.remediation import (
    ActionKind,
    RemediationAction,
    RemediationPhase,
    RemediationPlan,
    Risk,
)
from dq_rca.domain.report import IncidentReport, IncidentStatus
from dq_rca.domain.runs import DatasetIO, PipelineRun, RunStatus

__all__ = [
    "ActionKind",
    "Band",
    "BatchRef",
    "BatchSpec",
    "Catalog",
    "ChangeEvent",
    "ChangeKind",
    "CheckKind",
    "ColumnContract",
    "ColumnProfile",
    "ColumnSchema",
    "DataContract",
    "DatasetDefaults",
    "DatasetIO",
    "DatasetKind",
    "DatasetProfile",
    "DatasetSpec",
    "Diagnosis",
    "Evidence",
    "EvidenceSource",
    "Finding",
    "HumanRequest",
    "HumanRequestKind",
    "HumanResponse",
    "Hypothesis",
    "Incident",
    "IncidentReport",
    "IncidentStatus",
    "IntegrationLevel",
    "LineageEdge",
    "LineageGraph",
    "PipelineRun",
    "RemediationAction",
    "RemediationPhase",
    "RemediationPlan",
    "Risk",
    "RootCause",
    "RuleSource",
    "RuledOut",
    "RunStatus",
    "Severity",
    "Tier",
    "schema_fingerprint",
]
