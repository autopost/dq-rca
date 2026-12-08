"""Run one scenario: generate batches, schedule jobs, inject the fault, record ground truth.

Every job execution is scheduled on the simulated clock first and then executed in time
order, so runner faults (re-runs, late loads) interleave with later batches exactly as
they would in a scheduler.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from random import Random

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from dq_rca.generator.changes import ChangeLog, build_change_log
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


def simulate(
    conn: Connection, scenario: ResolvedScenario, clock: SimClock | None = None
) -> SimulationResult:
    """Run ``scenario`` against an empty platform (call ``reset`` first)."""
    clock = clock or SimClock()
    fault = _build_fault(scenario)
    change_log = build_change_log(scenario, clock, fault.change_timing if fault else None)
    runner = PipelineRunner(
        conn, change_log.version_of, Random(f"runs:{scenario.scenario_id}:{scenario.seed}")
    )
    shop = Shop(scenario.seed, clock)

    schedule: list[tuple[datetime, int, Callable[[], None]]] = []
    for batch in range(scenario.total_batches):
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
            schedule.append(
                (at, len(schedule), partial(runner.transform, job, statement, batch_id, at))
            )

    for _, _, run in sorted(schedule, key=lambda item: item[:2]):
        run()

    _write_changes(conn, change_log)
    _write_ground_truth(conn, scenario, clock.batch_id(scenario.at_batch), change_log)
    return SimulationResult(
        scenario=scenario,
        onset_batch_id=clock.batch_id(scenario.at_batch),
        runs=runner.runs,
        changes=len(change_log.changes),
        causal_change_id=change_log.causal_change_id,
        row_counts=_row_counts(conn),
    )


def _build_fault(scenario: ResolvedScenario) -> Fault | None:
    if scenario.fault is None or scenario.target is None:
        return None
    return FAULTS[scenario.fault](scenario.target, scenario.params, scenario.at_batch)


def _write_changes(conn: Connection, change_log: ChangeLog) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO meta.change_log "
            "(change_id, kind, target, version, description, author, occurred_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (c.change_id, c.kind, c.target, c.version, c.description, c.author, c.occurred_at)
                for c in change_log.changes
            ],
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
