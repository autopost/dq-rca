"""In-memory ``StateStore`` for unit tests of the runtime. Same semantics as Postgres."""

from collections.abc import Iterable, Sequence
from datetime import datetime

from dq_rca.domain import (
    DatasetProfile,
    Finding,
    Incident,
    IncidentReport,
    LineageEdge,
    LineageGraph,
    PipelineRun,
)


class InMemoryStateStore:
    def __init__(self) -> None:
        self._runs: dict[str, PipelineRun] = {}
        self._profiles: dict[tuple[str, str], DatasetProfile] = {}
        self._findings: dict[tuple[str, str], list[Finding]] = {}
        self._incidents: dict[str, tuple[Incident, datetime]] = {}
        self.reports: list[IncidentReport] = []

    def save_runs(self, runs: Iterable[PipelineRun]) -> list[PipelineRun]:
        new = [run for run in runs if run.run_id not in self._runs]
        self._runs.update((run.run_id, run) for run in new)
        return new

    def runs_for_batch(self, batch_id: str) -> Sequence[PipelineRun]:
        runs = (run for run in self._runs.values() if run.batch_id == batch_id)
        return sorted(runs, key=lambda run: run.started_at)

    def run(self, run_id: str) -> PipelineRun | None:
        return self._runs.get(run_id)

    def previous_run(self, job_name: str, before: datetime) -> PipelineRun | None:
        earlier = [
            r for r in self._runs.values() if r.job_name == job_name and r.started_at < before
        ]
        return max(earlier, key=lambda r: r.started_at, default=None)

    def lineage(self) -> LineageGraph:
        edges = {
            (i.dataset, o.dataset, run.job_name)
            for run in self._runs.values()
            for i in run.inputs
            for o in run.outputs
        }
        return LineageGraph(
            LineageEdge(upstream=u, downstream=d, job_name=j) for u, d, j in sorted(edges)
        )

    def save_profile(self, profile: DatasetProfile) -> None:
        self._profiles[(profile.dataset, profile.batch.batch_id)] = profile

    def recent_profiles(
        self, dataset: str, limit: int, exclude_batch: str | None = None
    ) -> Sequence[DatasetProfile]:
        profiles = [
            p
            for (d, batch_id), p in self._profiles.items()
            if d == dataset and batch_id != exclude_batch
        ]
        return sorted(profiles, key=lambda p: p.profiled_at, reverse=True)[:limit]

    def profile(self, dataset: str, batch_id: str) -> DatasetProfile | None:
        return self._profiles.get((dataset, batch_id))

    def replace_findings(
        self, dataset: str, batch_id: str, findings: Sequence[Finding], detected_at: datetime
    ) -> None:
        self._findings[(dataset, batch_id)] = list(findings)

    def findings_for_batch(self, batch_id: str) -> Sequence[Finding]:
        return [
            f
            for (_, b), findings in sorted(self._findings.items())
            if b == batch_id
            for f in findings
        ]

    def save_incident(self, incident: Incident, seen_at: datetime) -> None:
        self._incidents[incident.incident_id] = (incident, seen_at)

    def update_incident(self, incident: Incident, seen_at: datetime) -> None:
        self._incidents[incident.incident_id] = (incident, seen_at)

    def recent_incidents(self, since: datetime) -> Sequence[Incident]:
        return [incident for incident, seen in self._incidents.values() if seen >= since]

    def mark_ongoing(self, incident_id: str, batch_id: str, seen_at: datetime) -> None:
        incident, _ = self._incidents[incident_id]
        if batch_id != incident.batch_id and batch_id not in incident.ongoing_batches:
            incident = incident.model_copy(
                update={"ongoing_batches": [*incident.ongoing_batches, batch_id]}
            )
        self._incidents[incident_id] = (incident, seen_at)

    def incidents(self) -> list[Incident]:
        return [incident for incident, _ in self._incidents.values()]

    def save_report(self, report: IncidentReport) -> None:
        self.reports.append(report)
