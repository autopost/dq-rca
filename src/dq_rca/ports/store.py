from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Protocol

from dq_rca.domain import (
    DatasetProfile,
    Finding,
    Incident,
    IncidentReport,
    LineageGraph,
    PipelineRun,
)


class StateStore(Protocol):
    """DQ-RCA's own state and its read model of observed metadata.

    Unlike the other ports this is not an integration point: it is DQ-RCA's
    persistence. The interface grows with the build steps; it is kept to what the
    current steps use.
    """

    # --- Ingested run events -------------------------------------------------------
    def save_runs(self, runs: Iterable[PipelineRun]) -> Sequence[PipelineRun]:
        """Store runs and return the ones not stored before."""
        ...

    def runs_for_batch(self, batch_id: str) -> Sequence[PipelineRun]:
        """Runs of ``batch_id`` seen so far, oldest first."""
        ...

    def run(self, run_id: str) -> PipelineRun | None: ...

    def previous_run(self, job_name: str, before: datetime) -> PipelineRun | None:
        """The latest run of ``job_name`` that started before ``before``."""
        ...

    def lineage(self) -> LineageGraph:
        """Lineage derived from ingested run events; empty at integration level L0."""
        ...

    # --- Profiles and findings -----------------------------------------------------
    def save_profile(self, profile: DatasetProfile) -> None:
        """Store a profile, replacing an earlier profile of the same dataset batch."""
        ...

    def recent_profiles(
        self, dataset: str, limit: int, exclude_batch: str | None = None
    ) -> Sequence[DatasetProfile]:
        """Most recent profiles of ``dataset``, newest first; the baseline window."""
        ...

    def profile(self, dataset: str, batch_id: str) -> DatasetProfile | None: ...

    def replace_findings(
        self, dataset: str, batch_id: str, findings: Sequence[Finding], detected_at: datetime
    ) -> None:
        """Set the current findings of one dataset batch."""
        ...

    def findings_for_batch(self, batch_id: str) -> Sequence[Finding]: ...

    # --- Incidents -----------------------------------------------------------------
    def save_incident(self, incident: Incident, seen_at: datetime) -> None: ...

    def recent_incidents(self, since: datetime) -> Sequence[Incident]:
        """Incidents last seen at or after ``since``: candidates for deduplication."""
        ...

    def update_incident(self, incident: Incident, seen_at: datetime) -> None:
        """Replace an incident's document with a revision of it (same id)."""
        ...

    def mark_ongoing(self, incident_id: str, batch_id: str, seen_at: datetime) -> None:
        """Record that the incident's anomaly persisted in ``batch_id``."""
        ...

    def save_report(self, report: IncidentReport) -> None: ...
