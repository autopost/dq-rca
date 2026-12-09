"""``RunEventSource`` for the native runner: reads ``meta.pipeline_runs`` and ``meta.run_io``.

The runner reports schemas as field lists (the OpenLineage schema facet shape); this
adapter turns them into domain ``ColumnSchema`` lists, so run events and profiles share
one fingerprint. An OpenLineage adapter would map run events the same way.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from psycopg import Connection

from dq_rca.domain import ColumnSchema, DatasetIO, PipelineRun


class NativeRunEventSource:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def fetch_runs(self, since: datetime) -> Sequence[PipelineRun]:
        """Runs that finished after ``since``, in order of completion."""
        runs = self._conn.execute(
            "SELECT run_id::text, job_name, job_version, batch_id, status, started_at, "
            "finished_at FROM meta.pipeline_runs WHERE finished_at > %s "
            "ORDER BY finished_at, run_id",
            (since,),
        ).fetchall()
        if not runs:
            return []
        io: defaultdict[tuple[str, str], list[DatasetIO]] = defaultdict(list)
        for run_id, dataset, direction, schema in self._conn.execute(
            "SELECT run_id::text, dataset, direction, schema FROM meta.run_io "
            "WHERE run_id = ANY(%s::uuid[]) ORDER BY dataset",
            ([row[0] for row in runs],),
        ):
            io[(run_id, direction)].append(DatasetIO(dataset=dataset, columns=_columns(schema)))
        return [
            PipelineRun(
                run_id=run_id,
                job_name=job_name,
                job_version=job_version,
                batch_id=batch_id,
                status=status,
                started_at=started_at,
                finished_at=finished_at,
                inputs=io[(run_id, "input")],
                outputs=io[(run_id, "output")],
            )
            for run_id, job_name, job_version, batch_id, status, started_at, finished_at in runs
        ]


def _columns(schema: list[dict[str, Any]] | None) -> list[ColumnSchema] | None:
    if schema is None:
        return None
    return [ColumnSchema(name=field["name"], data_type=field["type"]) for field in schema]
