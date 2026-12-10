"""Runtime behavior over time, with in-memory fakes for the warehouse and run events."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from dq_rca.adapters.clock import ManualClock
from dq_rca.adapters.store.memory import InMemoryStateStore
from dq_rca.detection import Monitor
from dq_rca.domain import (
    BatchRef,
    Catalog,
    CheckKind,
    DatasetIO,
    DatasetProfile,
    DatasetSpec,
    Incident,
    IntegrationLevel,
    PipelineRun,
    RunStatus,
)
from dq_rca.runtime import DetectionRuntime
from tests.factories import make_profile

START = datetime(2026, 3, 2, tzinfo=UTC)
ONSET = 20


class FakeWarehouse:
    """Profiles every batch normally, except overrides for (dataset, batch)."""

    def __init__(self, clock: ManualClock, overrides: dict[tuple[str, int], int]) -> None:
        self._clock = clock
        self._overrides = overrides

    def profile(self, dataset: str, spec: DatasetSpec, batch: BatchRef) -> DatasetProfile:
        number = int(batch.batch_id.removeprefix("b"))
        rows = self._overrides.get((dataset, number), 600 + (number % 5) * 4)
        return make_profile(dataset, number, row_count=rows, distinct_order_ids=rows).model_copy(
            update={"batch": batch, "profiled_at": self._clock.now()}
        )


class FakeRuns:
    """Run events that become visible once the clock passes their finish time."""

    def __init__(self, clock: ManualClock, runs: list[PipelineRun]) -> None:
        self._clock = clock
        self._runs = runs

    def fetch_runs(self, since: datetime) -> Sequence[PipelineRun]:
        now = self._clock.now()
        return [r for r in self._runs if r.finished_at and since < r.finished_at <= now]


def run(job: str, inputs: list[str], output: str, batch: int, delay: timedelta) -> PipelineRun:
    started = START + timedelta(hours=batch + 1) + delay
    return PipelineRun(
        run_id=f"{job}-{batch}-{delay.total_seconds():.0f}",
        job_name=job,
        batch_id=f"b{batch:04d}",
        status=RunStatus.COMPLETED,
        started_at=started,
        finished_at=started + timedelta(seconds=10),
        inputs=[DatasetIO(dataset=d) for d in inputs],
        outputs=[DatasetIO(dataset=output)],
    )


def pipeline(batches: int, late_load: int | None = None) -> list[PipelineRun]:
    runs = []
    for b in range(batches):
        load_delay = timedelta(hours=3) if b == late_load else timedelta(minutes=5)
        runs.append(run("load_orders", ["src.orders"], "raw.orders", b, load_delay))
        runs.append(run("build", ["raw.orders"], "staging.orders", b, timedelta(minutes=15)))
    return runs


def simulate(
    runs: list[PipelineRun],
    overrides: dict[tuple[str, int], int],
    until_batch: int,
    investigated: list[Incident] | None = None,
) -> tuple[list[tuple[datetime, Incident]], InMemoryStateStore]:
    clock = ManualClock(START)
    store = InMemoryStateStore()
    runtime = DetectionRuntime(
        level=IntegrationLevel.L1,
        catalog=Catalog(),
        monitor=Monitor(FakeWarehouse(clock, overrides), store, clock),
        store=store,
        clock=clock,
        runs=FakeRuns(clock, runs),
        on_incident=investigated.append if investigated is not None else None,
    )
    opened = []
    now = START
    while now < START + timedelta(hours=until_batch + 6):
        now += timedelta(minutes=5)
        clock.set(now)
        opened += [(now, incident) for incident in runtime.tick()]
    return opened, store


def test_incident_is_opened_at_the_watermark_with_the_upstream_origin() -> None:
    overrides = {("raw.orders", ONSET): 1200, ("staging.orders", ONSET): 1200}
    opened, _ = simulate(pipeline(ONSET + 3), overrides, ONSET + 3)

    [(at, incident)] = opened
    assert incident.batch_id == f"b{ONSET:04d}"
    assert incident.origin_dataset == "raw.orders"
    assert incident.anomaly_type is CheckKind.VOLUME
    batch_opened = START + timedelta(hours=ONSET + 1, minutes=5)
    assert batch_opened + timedelta(hours=1) <= at < batch_opened + timedelta(hours=1, minutes=10)


def test_missing_output_then_late_arrival_continue_one_incident() -> None:
    opened, store = simulate(pipeline(ONSET + 3, late_load=ONSET), {}, ONSET + 3)

    [(_, incident)] = opened
    assert incident.origin_dataset == "raw.orders"
    assert incident.anomaly_type is CheckKind.FRESHNESS
    # The late load re-profiled the batch and was attached, not opened anew.
    assert store.incidents()[0].incident_id == incident.incident_id
    assert len(store.incidents()) == 1


def test_no_incident_without_anomalies() -> None:
    opened, _ = simulate(pipeline(ONSET + 3), {}, ONSET + 3)
    assert opened == []


def test_late_data_revises_the_incident_and_asks_for_a_new_diagnosis() -> None:
    investigated: list[Incident] = []
    simulate(pipeline(ONSET + 3, late_load=ONSET), {}, ONSET + 3, investigated)

    first, revised = investigated
    assert (first.revision, revised.revision) == (0, 1)
    assert revised.incident_id == first.incident_id
    ids = [f.finding_id for f in revised.findings if f.dataset == "raw.orders"]
    assert f"raw.orders/b{ONSET:04d}/freshness/_/learned/missing" in ids  # before arrival
    assert f"raw.orders/b{ONSET:04d}/freshness/_/learned/lag_seconds" in ids  # after arrival
