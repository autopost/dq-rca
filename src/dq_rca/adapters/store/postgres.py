"""``StateStore`` on PostgreSQL: the ``dq`` schema (sql/20_state.sql).

Domain objects are stored as JSONB documents next to the columns used for lookup, so
the schema does not have to follow every change of the domain model.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime

from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from dq_rca.domain import (
    DatasetProfile,
    Finding,
    Incident,
    IncidentReport,
    LineageEdge,
    LineageGraph,
    PipelineRun,
)


class PostgresStateStore:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def save_runs(self, runs: Iterable[PipelineRun]) -> list[PipelineRun]:
        candidates = {run.run_id: run for run in runs}
        if not candidates:
            return []
        known = {
            row[0]
            for row in self._conn.execute(
                "SELECT run_id FROM dq.run_events WHERE run_id = ANY(%s)", (list(candidates),)
            )
        }
        new = [run for run_id, run in candidates.items() if run_id not in known]
        if not new:
            return []
        edges = {
            (i.dataset, o.dataset, run.job_name, run.started_at)
            for run in new
            for i in run.inputs
            for o in run.outputs
        }
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO dq.run_events "
                "(run_id, job_name, batch_id, started_at, finished_at, run) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (r.run_id, r.job_name, r.batch_id, r.started_at, r.finished_at, _json(r))
                    for r in new
                ],
            )
            cur.executemany(
                "INSERT INTO dq.lineage_edges (upstream, downstream, job_name, first_seen_at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                sorted(edges),
            )
        return new

    def runs_for_batch(self, batch_id: str) -> Sequence[PipelineRun]:
        rows = self._conn.execute(
            "SELECT run FROM dq.run_events WHERE batch_id = %s ORDER BY started_at, run_id",
            (batch_id,),
        ).fetchall()
        return [PipelineRun.model_validate(row[0]) for row in rows]

    def run(self, run_id: str) -> PipelineRun | None:
        row = self._conn.execute(
            "SELECT run FROM dq.run_events WHERE run_id = %s", (run_id,)
        ).fetchone()
        return PipelineRun.model_validate(row[0]) if row else None

    def previous_run(self, job_name: str, before: datetime) -> PipelineRun | None:
        row = self._conn.execute(
            "SELECT run FROM dq.run_events WHERE job_name = %s AND started_at < %s "
            "ORDER BY started_at DESC LIMIT 1",
            (job_name, before),
        ).fetchone()
        return PipelineRun.model_validate(row[0]) if row else None

    def lineage(self) -> LineageGraph:
        rows = self._conn.execute(
            "SELECT upstream, downstream, job_name FROM dq.lineage_edges ORDER BY 1, 2, 3"
        ).fetchall()
        return LineageGraph(LineageEdge(upstream=u, downstream=d, job_name=j) for u, d, j in rows)

    def save_profile(self, profile: DatasetProfile) -> None:
        self._conn.execute(
            "INSERT INTO dq.profile_history "
            "(dataset, batch_id, profiled_at, row_count, schema_hash, profile) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dataset, batch_id) DO UPDATE SET profiled_at = EXCLUDED.profiled_at, "
            "row_count = EXCLUDED.row_count, schema_hash = EXCLUDED.schema_hash, "
            "profile = EXCLUDED.profile",
            (
                profile.dataset,
                profile.batch.batch_id,
                profile.profiled_at,
                profile.row_count,
                profile.schema_hash,
                _json(profile),
            ),
        )

    def recent_profiles(
        self, dataset: str, limit: int, exclude_batch: str | None = None
    ) -> Sequence[DatasetProfile]:
        rows = self._conn.execute(
            "SELECT profile FROM dq.profile_history "
            "WHERE dataset = %s AND batch_id IS DISTINCT FROM %s "
            "ORDER BY profiled_at DESC LIMIT %s",
            (dataset, exclude_batch, limit),
        ).fetchall()
        return [DatasetProfile.model_validate(row[0]) for row in rows]

    def profile(self, dataset: str, batch_id: str) -> DatasetProfile | None:
        row = self._conn.execute(
            "SELECT profile FROM dq.profile_history WHERE dataset = %s AND batch_id = %s",
            (dataset, batch_id),
        ).fetchone()
        return DatasetProfile.model_validate(row[0]) if row else None

    def replace_findings(
        self, dataset: str, batch_id: str, findings: Sequence[Finding], detected_at: datetime
    ) -> None:
        with self._conn.transaction():
            self._conn.execute(
                "DELETE FROM dq.findings WHERE dataset = %s AND batch_id = %s",
                (dataset, batch_id),
            )
            with self._conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO dq.findings (finding_id, dataset, batch_id, detected_at, finding) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    [
                        (
                            f.finding_id,
                            dataset,
                            batch_id,
                            detected_at,
                            _json(f),
                        )
                        for f in findings
                    ],
                )

    def findings_for_batch(self, batch_id: str) -> Sequence[Finding]:
        rows = self._conn.execute(
            "SELECT finding FROM dq.findings WHERE batch_id = %s ORDER BY dataset, finding_id",
            (batch_id,),
        ).fetchall()
        return [Finding.model_validate(row[0]) for row in rows]

    def save_incident(self, incident: Incident, seen_at: datetime) -> None:
        self._conn.execute(
            "INSERT INTO dq.incidents (incident_id, batch_id, origin, severity, opened_at, "
            "last_seen_at, incident) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                incident.incident_id,
                incident.batch_id,
                incident.origin_dataset,
                incident.severity.value,
                seen_at,
                seen_at,
                _json(incident),
            ),
        )

    def update_incident(self, incident: Incident, seen_at: datetime) -> None:
        self._conn.execute(
            "UPDATE dq.incidents SET incident = %s, severity = %s, "
            "last_seen_at = greatest(last_seen_at, %s) WHERE incident_id = %s",
            (_json(incident), incident.severity.value, seen_at, incident.incident_id),
        )

    def recent_incidents(self, since: datetime) -> Sequence[Incident]:
        rows = self._conn.execute(
            "SELECT incident FROM dq.incidents WHERE last_seen_at >= %s ORDER BY opened_at",
            (since,),
        ).fetchall()
        return [Incident.model_validate(row[0]) for row in rows]

    def mark_ongoing(self, incident_id: str, batch_id: str, seen_at: datetime) -> None:
        self._conn.execute(
            "UPDATE dq.incidents SET last_seen_at = greatest(last_seen_at, %(seen)s), "
            "incident = CASE WHEN batch_id = %(batch)s "
            "  OR incident -> 'ongoing_batches' ? %(batch)s THEN incident "
            "  ELSE jsonb_set(incident, '{ongoing_batches}', "
            "                 (incident -> 'ongoing_batches') || to_jsonb(%(batch)s::text)) END "
            "WHERE incident_id = %(id)s",
            {"seen": seen_at, "batch": batch_id, "id": incident_id},
        )

    def save_report(self, report: IncidentReport) -> None:
        self._conn.execute(
            "UPDATE dq.incidents SET report = %s WHERE incident_id = %s",
            (_json(report), report.incident.incident_id),
        )

    # --- Not part of the port: read-side queries for the CLI ------------------------

    def incidents_with_reports(self) -> list[tuple[Incident, datetime, IncidentReport | None]]:
        """Every incident, oldest first, with when it opened and its latest report."""
        rows = self._conn.execute(
            "SELECT incident, opened_at, report FROM dq.incidents ORDER BY opened_at, incident_id"
        ).fetchall()
        return [
            (
                Incident.model_validate(incident),
                opened_at,
                IncidentReport.model_validate(report) if report is not None else None,
            )
            for incident, opened_at, report in rows
        ]

    def report(self, incident_id: str) -> IncidentReport | None:
        row = self._conn.execute(
            "SELECT report FROM dq.incidents WHERE incident_id = %s", (incident_id,)
        ).fetchone()
        return IncidentReport.model_validate(row[0]) if row and row[0] is not None else None


def _json(model: BaseModel) -> Jsonb:
    return Jsonb(model.model_dump(mode="json"))
