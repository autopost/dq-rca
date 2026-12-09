"""Native pipeline runner: executes jobs and emits run events (ADR-0008, ADR-0010).

Each job runs in its own transaction together with its run event, so the warehouse and
``meta`` never disagree about what ran. The schema of every input and output is read
from the database at run time: observed, not declared. It is recorded as a list of
fields, like OpenLineage's schema facet; consumers fingerprint it themselves.
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from random import Random

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from dq_rca.generator.jobs import LoadJob, Statement, TransformJob
from dq_rca.generator.shop import Record

VersionLookup = Callable[[str, datetime], str]
Schema = list[dict[str, str]]
"""Fields as ``[{"name": ..., "type": ...}]``, in column order."""

_PG_TYPES: dict[type, str] = {
    str: "text",
    Decimal: "numeric",
    int: "integer",
    float: "double precision",
    datetime: "timestamp with time zone",
}


class PipelineRunner:
    def __init__(self, conn: Connection, version_of: VersionLookup, rng: Random) -> None:
        self._conn = conn
        self._version_of = version_of
        self._rng = rng
        self.runs = 0

    def load(self, job: LoadJob, batch_id: str, records: Sequence[Record], at: datetime) -> None:
        """Land a feed as-is. Fields unknown to the table become new columns."""
        source_schema = _record_schema(records)
        with self._conn.transaction():
            columns = self._ensure_columns(job.dataset, source_schema)
            target = _table(job.dataset)
            names = sql.SQL(", ").join(map(sql.Identifier, [*columns, "batch_id", "loaded_at"]))
            with (
                self._conn.cursor() as cur,
                cur.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(target, names)) as copy,
            ):
                for record in records:
                    copy.write_row([*(record.get(c) for c in columns), batch_id, at])
            self._record_run(
                job.name,
                batch_id,
                at,
                inputs=[(job.source, _fields(source_schema) if records else None)],
                outputs=[job.dataset],
            )

    def transform(
        self, job: TransformJob, statement: Statement, batch_id: str, at: datetime
    ) -> None:
        with self._conn.transaction():
            self._conn.execute(statement, {"batch_id": batch_id, "loaded_at": at})
            self._record_run(
                job.name,
                batch_id,
                at,
                inputs=[(dataset, self._table_schema(dataset)) for dataset in job.inputs],
                outputs=[job.output],
            )

    def _record_run(
        self,
        job_name: str,
        batch_id: str,
        started_at: datetime,
        inputs: Sequence[tuple[str, Schema | None]],
        outputs: Sequence[str],
    ) -> None:
        run_id = uuid.UUID(int=self._rng.getrandbits(128), version=4)
        finished_at = started_at + timedelta(seconds=self._rng.uniform(2, 40))
        self._conn.execute(
            "INSERT INTO meta.pipeline_runs "
            "(run_id, job_name, job_version, batch_id, status, started_at, finished_at) "
            "VALUES (%s, %s, %s, %s, 'completed', %s, %s)",
            (
                run_id,
                job_name,
                self._version_of(job_name, started_at),
                batch_id,
                started_at,
                finished_at,
            ),
        )
        io = [(dataset, "input", schema) for dataset, schema in inputs]
        io += [(dataset, "output", self._table_schema(dataset)) for dataset in outputs]
        with self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO meta.run_io (run_id, dataset, direction, schema) "
                "VALUES (%s, %s, %s, %s)",
                [
                    (run_id, dataset, direction, Jsonb(schema) if schema is not None else None)
                    for dataset, direction, schema in io
                ],
            )
        self.runs += 1

    def _ensure_columns(self, dataset: str, schema: dict[str, str]) -> list[str]:
        """Return the feed's columns, adding any the table does not have yet."""
        existing = self._columns(dataset)
        for name, data_type in schema.items():
            if name not in existing:
                self._conn.execute(
                    sql.SQL("ALTER TABLE {} ADD COLUMN {} {}").format(
                        _table(dataset),
                        sql.Identifier(name),
                        sql.SQL(data_type),
                    )
                )
        return list(schema)

    def _columns(self, dataset: str) -> dict[str, str]:
        schema, table = dataset.split(".", 1)
        rows = self._conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
            (schema, table),
        ).fetchall()
        return {name: data_type for name, data_type in rows}

    def _table_schema(self, dataset: str) -> Schema:
        return _fields(self._columns(dataset))


def _table(dataset: str) -> sql.Identifier:
    schema, table = dataset.split(".", 1)
    return sql.Identifier(schema, table)


def _fields(columns: dict[str, str]) -> Schema:
    return [{"name": name, "type": data_type} for name, data_type in columns.items()]


def _record_schema(records: Sequence[Record]) -> dict[str, str]:
    """Field names and types of a feed, in first-seen order."""
    schema: dict[str, str] = {}
    for record in records:
        for name, value in record.items():
            if value is not None and name not in schema:
                schema[name] = _PG_TYPES[type(value)]
    return schema
