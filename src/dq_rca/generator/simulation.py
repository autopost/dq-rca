"""Run one scenario: generate batches, schedule jobs, inject the fault, record ground truth.

Every job execution and change event is scheduled on the simulated clock first and then
executed in time order, so runner faults (re-runs, late loads) interleave with later
batches exactly as they would in a scheduler.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from random import Random

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from dq_rca.generator.changes import Change, ChangeLog, build_change_log
from dq_rca.generator.clock import SimClock
from dq_rca.generator.faults import FAULTS, Fault
from dq_rca.generator.jobs import LOAD_JOBS, TRANSFORM_JOBS
from dq_rca.generator.runner import PipelineRunner
from dq_rca.generator.scenario import ResolvedScenario
from dq_rca.generator.shop import Shop

OWNED_SCHEMAS = ("raw", "staging", "mart", "meta", "sim")
"""Schemas owned by the simulated platform. DQ-RCA's own ``dq`` schema is not touched."""

SCHEMA_FILES = ("00_pipeline.sql", "10_meta.sql", "30_simulation.sql")


@dataclass(frozen=True)
class SimulationResult:
    scenario: ResolvedScenario
    onset_batch_id: str
    runs: int
    changes: int
    causal_change_id: str | None
    row_counts: dict[str, int]


def reset(conn: Connection, sql_dir: Path) -> None:
    """Drop and re-create the simulated platform's schemas."""
    with conn.transaction():
        conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.SQL(", ").join(map(sql.Identifier, OWNED_SCHEMAS))
            )
        )
        for name in SCHEMA_FILES:
            conn.execute((sql_dir / name).read_bytes())


class Simulation:
    """One scenario run, advanced in steps on the simulated clock.

    All job executions and change events are scheduled up front and executed in time
    order by ``advance_to``. An observer that advances in lockstep (the eval harness
    runs DQ-RCA this way) sees the platform exactly as it is at each moment: rows,
    schemas, run events and change events that have not happened yet do not exist.
    """

    def __init__(
        self, conn: Connection, scenario: ResolvedScenario, clock: SimClock | None = None
    ) -> None:
        self.scenario = scenario
        self.clock = clock or SimClock()
        self._conn = conn
        fault = _build_fault(scenario)
        self._change_log = build_change_log(
            scenario, self.clock, fault.change_timing if fault else None
        )
        self._runner = PipelineRunner(
            conn,
            self._change_log.version_of,
            Random(f"runs:{scenario.scenario_id}:{scenario.seed}"),
        )
        self._pending = sorted(self._schedule(fault), key=lambda item: item[:2])
        self.now = self.clock.start
        _write_ground_truth(
            conn, scenario, self.clock.batch_id(scenario.at_batch), self._change_log
        )

    @property
    def end(self) -> datetime:
        """Time of the last scheduled action."""
        return self._pending[-1][0] if self._pending else self.now

    @property
    def finished(self) -> bool:
        return not self._pending

    def advance_to(self, until: datetime) -> None:
        """Execute every action scheduled at or before ``until``."""
        while self._pending and self._pending[0][0] <= until:
            _, _, action = self._pending.pop(0)
            action()
        self.now = max(self.now, until)

    def run_to_end(self) -> SimulationResult:
        self.advance_to(self.end)
        return self.result()

    def result(self) -> SimulationResult:
        return SimulationResult(
            scenario=self.scenario,
            onset_batch_id=self.clock.batch_id(self.scenario.at_batch),
            runs=self._runner.runs,
            changes=len(self._change_log.changes),
            causal_change_id=self._change_log.causal_change_id,
            row_counts=_row_counts(self._conn),
        )

    def _schedule(self, fault: Fault | None) -> list[tuple[datetime, int, Callable[[], None]]]:
        clock, runner = self.clock, self._runner
        shop = Shop(self.scenario.seed, clock)
        schedule: list[tuple[datetime, int, Callable[[], None]]] = []
        for batch in range(self.scenario.total_batches):
            batch_id = clock.batch_id(batch)
            window_end = clock.window_end(batch)
            faulty = fault if fault is not None and fault.active(batch) else None
            data = shop.batch(batch)
            feeds = {"raw.orders": data.orders, "raw.payments": data.payments}

            for load in LOAD_JOBS:
                records = feeds[load.dataset]
                offsets = [load.offset]
                if faulty:
                    records = faulty.deliver(load.dataset, records)
                    offsets = faulty.load_offsets(load.dataset, offsets)
                for offset in offsets:
                    at = window_end + offset
                    action = partial(runner.load, load, batch_id, records, at)
                    schedule.append((at, len(schedule), action))

            for job in TRANSFORM_JOBS:
                statement = (faulty.statement(job.name) if faulty else None) or job.statement
                at = window_end + job.offset
                action = partial(runner.transform, job, statement, batch_id, at)
                schedule.append((at, len(schedule), action))

        for change in self._change_log.changes:
            action = partial(_write_change, self._conn, change)
            schedule.append((change.occurred_at, len(schedule), action))
        return schedule


def simulate(
    conn: Connection, scenario: ResolvedScenario, clock: SimClock | None = None
) -> SimulationResult:
    """Run ``scenario`` to the end against an empty platform (call ``reset`` first)."""
    return Simulation(conn, scenario, clock).run_to_end()


def _build_fault(scenario: ResolvedScenario) -> Fault | None:
    if scenario.fault is None or scenario.target is None:
        return None
    return FAULTS[scenario.fault](scenario.target, scenario.params, scenario.at_batch)


def _write_change(conn: Connection, change: Change) -> None:
    conn.execute(
        "INSERT INTO meta.change_log "
        "(change_id, kind, target, version, description, author, occurred_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            change.change_id,
            change.kind,
            change.target,
            change.version,
            change.description,
            change.author,
            change.occurred_at,
        ),
    )


def _write_ground_truth(
    conn: Connection, scenario: ResolvedScenario, onset_batch_id: str, change_log: ChangeLog
) -> None:
    conn.execute(
        "INSERT INTO sim.injected_faults (scenario_id, seed, batch_id, fault, target_dataset, "
        "params, expected_origin, expected_cause, causal_change_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            scenario.scenario_id,
            scenario.seed,
            onset_batch_id,
            scenario.fault or "none",
            scenario.target,
            Jsonb(scenario.params),
            scenario.expected_origin,
            scenario.expected_cause,
            change_log.causal_change_id,
        ),
    )


def _row_counts(conn: Connection) -> dict[str, int]:
    datasets = [load.dataset for load in LOAD_JOBS] + [job.output for job in TRANSFORM_JOBS]
    counts: dict[str, int] = {}
    for dataset in datasets:
        schema, table = dataset.split(".", 1)
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        row = conn.execute(query).fetchone()
        counts[dataset] = int(row[0]) if row else 0
    return counts
