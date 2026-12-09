"""Lockstep harness: the simulated pipeline and DQ-RCA advance on one clock (ADR-0017).

Each step executes the pipeline's scheduled actions up to time ``t`` and then lets
DQ-RCA react at ``t``. DQ-RCA therefore sees the warehouse, run events and change log
exactly as they were at that moment, including schemas, which a replay over finished
tables could not reproduce. Only this harness imports both the generator and the core.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from psycopg import Connection, sql

from dq_rca.adapters.clock import ManualClock
from dq_rca.adapters.runs.native import NativeRunEventSource
from dq_rca.adapters.store.postgres import PostgresStateStore
from dq_rca.adapters.warehouse.postgres import PostgresProfiler
from dq_rca.detection import DetectionConfig, Monitor
from dq_rca.domain import Catalog, Incident, IntegrationLevel
from dq_rca.generator.scenario import ResolvedScenario, ScenarioSpec
from dq_rca.generator.simulation import Simulation, SimulationResult, reset
from dq_rca.ports import Clock
from dq_rca.runtime import DetectionRuntime, RuntimeConfig

STATE_SCHEMA_FILE = "20_state.sql"
DEFAULT_STEP = timedelta(minutes=5)


@dataclass(frozen=True)
class OpenedIncident:
    incident: Incident
    opened_at: datetime


@dataclass(frozen=True)
class DetectionRun:
    scenario: ResolvedScenario
    level: IntegrationLevel
    simulation: SimulationResult
    onset_at: datetime
    """When the faulty batch first reaches the warehouse."""
    incidents: list[OpenedIncident]

    @property
    def false_alarms(self) -> list[OpenedIncident]:
        """Incidents before the onset, or any incident in the clean scenario."""
        if self.scenario.fault is None:
            return list(self.incidents)
        return [i for i in self.incidents if i.opened_at < self.onset_at]

    @property
    def detections(self) -> list[OpenedIncident]:
        """Incidents after the onset whose origin is the injected one."""
        return [
            i
            for i in self.incidents
            if i.opened_at >= self.onset_at
            and i.incident.origin_dataset == self.scenario.expected_origin
        ]

    @property
    def detected(self) -> bool:
        return bool(self.detections)


def reset_state(conn: Connection, sql_dir: Path) -> None:
    """Drop and re-create DQ-RCA's own schema."""
    with conn.transaction():
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS dq CASCADE"))
        conn.execute((sql_dir / STATE_SCHEMA_FILE).read_bytes())


def run_detection(
    conn: Connection,
    spec: ScenarioSpec,
    seed: int,
    level: IntegrationLevel,
    *,
    catalog: Catalog,
    sql_dir: Path,
    detection: DetectionConfig | None = None,
    runtime_config: RuntimeConfig | None = None,
    step: timedelta = DEFAULT_STEP,
    investigator: Callable[[Clock], Callable[[Incident], object]] | None = None,
) -> DetectionRun:
    """Run ``spec`` in lockstep.

    ``investigator`` builds, after the reset, the callable that investigates each new
    incident. It runs synchronously with the clock stopped, so the agents see the world
    as of the moment the incident opened (A9).
    """
    reset(conn, sql_dir)
    reset_state(conn, sql_dir)
    scenario = spec.resolve(seed)
    simulation = Simulation(conn, scenario)
    clock = ManualClock(simulation.now)
    store = PostgresStateStore(conn)
    runtime = DetectionRuntime(
        level=level,
        catalog=catalog,
        monitor=Monitor(PostgresProfiler(conn, clock), store, clock, detection),
        store=store,
        clock=clock,
        runs=NativeRunEventSource(conn) if level.has_lineage else None,
        config=runtime_config,
        on_incident=investigator(clock) if investigator else None,
    )

    # Stop one settle period after the last action: the last batch's watermark has
    # passed by then. Running longer would make DQ-RCA (correctly) report that data
    # stopped arriving, which is an artifact of the simulation ending.
    end = simulation.end + runtime.config.settle
    now = simulation.now
    opened: list[OpenedIncident] = []
    while now < end:
        now += step
        simulation.advance_to(now)
        clock.set(now)
        opened += [OpenedIncident(incident, now) for incident in runtime.tick()]

    return DetectionRun(
        scenario=scenario,
        level=level,
        simulation=simulation.result(),
        onset_at=simulation.clock.window_end(scenario.at_batch),
        incidents=opened,
    )
