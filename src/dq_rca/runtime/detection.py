"""Detection runtime: when to profile, when a batch is complete, when to classify.

**L1+ (run events).** Each completed run triggers profiling of its outputs. A batch
opens with its first run; its watermark is ``opened_at + settle``. When the watermark
passes, datasets that produced output in earlier batches but not in this one are
reported missing, and the batch's findings are classified. A run that arrives after
the watermark re-profiles its outputs and re-classifies the batch; deduplication turns
that into a continuation of the existing incident rather than a new one. When that
changes the findings at the incident's origin, the incident is revised (findings from
before and after the late data, ``revision`` + 1) and handed to ``on_incident`` again,
so it is diagnosed with what is now known (ADR-0022).

**L0 (timer).** Each declared table is cut into time windows of its catalog grain on
its time column. A window is profiled once ``window_end + settle`` has passed, and all
datasets' findings for that window are classified together, without lineage.

Each newly opened incident is handed to ``on_incident``; in a deployment that starts its
incident graph (A1). The runtime itself knows nothing about LangGraph.

Batch state is kept in memory: the runtime is a single long-lived process per
deployment. Persisting it in the store is a straightforward extension.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict

from dq_rca.classification import classify, split_ongoing
from dq_rca.detection import Monitor
from dq_rca.domain import (
    BatchRef,
    Catalog,
    DatasetKind,
    Incident,
    IntegrationLevel,
    LineageGraph,
    PipelineRun,
    RunStatus,
)
from dq_rca.ports import Clock, RunEventSource, StateStore


class RuntimeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    settle: timedelta = timedelta(hours=1)
    """Allowed lateness: how long after a batch opens (L1) or a window ends (L0) its
    data is expected to be complete."""
    dedup_window: timedelta = timedelta(hours=3)
    """An incident last seen within this window can be continued by a new batch."""
    poll_lookback: timedelta = timedelta(hours=1)
    """How far back each poll asks for run events; already stored runs are skipped."""


@dataclass
class _Batch:
    opened_at: datetime
    produced: set[str] = field(default_factory=set)
    closed: bool = False


class DetectionRuntime:
    def __init__(
        self,
        *,
        level: IntegrationLevel,
        catalog: Catalog,
        monitor: Monitor,
        store: StateStore,
        clock: Clock,
        runs: RunEventSource | None = None,
        config: RuntimeConfig | None = None,
        on_incident: Callable[[Incident], object] | None = None,
    ) -> None:
        if level.has_lineage and runs is None:
            raise ValueError(f"integration level {level} needs a RunEventSource")
        self.level = level
        self.config = config or RuntimeConfig()
        self._catalog = catalog
        self._monitor = monitor
        self._store = store
        self._clock = clock
        self._runs = runs
        self._on_incident = on_incident
        self._batches: dict[str, _Batch] = {}
        self._known_outputs: set[str] = set()
        self._next_window: dict[str, datetime] = {}
        if not level.has_lineage:
            start = clock.now()
            for dataset in catalog.tables():
                spec = catalog.spec(dataset)
                if spec.batch is not None:
                    self._next_window[dataset] = _floor(start, spec.batch.grain)

    def tick(self) -> list[Incident]:
        """Process everything that is due at ``clock.now()``; return newly opened incidents."""
        if self.level.has_lineage:
            return self._tick_runs()
        return self._tick_windows()

    # --- L1+: run events and watermarks ----------------------------------------------
    def _tick_runs(self) -> list[Incident]:
        assert self._runs is not None
        now = self._clock.now()
        fetched = self._runs.fetch_runs(since=now - self.config.poll_lookback)
        new_runs = sorted(
            self._store.save_runs(fetched), key=lambda run: run.finished_at or run.started_at
        )
        late: set[str] = set()
        for run in new_runs:
            if run.status is not RunStatus.COMPLETED or run.batch_id is None:
                continue
            batch = self._batches.setdefault(run.batch_id, _Batch(opened_at=run.started_at))
            batch.opened_at = min(batch.opened_at, run.started_at)
            for output in run.outputs:
                self._observe_output(output.dataset, run.batch_id, batch)
            if batch.closed:
                late.add(run.batch_id)

        opened: list[Incident] = []
        due = sorted(
            (b for b in self._batches.items() if not b[1].closed),
            key=lambda item: item[1].opened_at,
        )
        for batch_id, batch in due:
            if batch.opened_at + self.config.settle > now:
                continue
            for dataset in sorted(self._known_outputs - batch.produced):
                self._monitor.report_missing(dataset, batch_id, now - batch.opened_at)
            self._known_outputs |= batch.produced
            batch.closed = True
            opened += self._classify(batch_id)
        for batch_id in sorted(late):
            opened += self._classify(batch_id)
        return opened

    def _observe_output(self, dataset: str, batch_id: str, batch: _Batch) -> None:
        spec = self._catalog.spec(dataset)
        if spec.kind is DatasetKind.SOURCE:
            return
        batch.produced.add(dataset)
        first_run = _first_producer(self._store.runs_for_batch(batch_id), dataset)
        lag = first_run.started_at - batch.opened_at if first_run else None
        self._monitor.observe(dataset, spec, BatchRef(batch_id=batch_id), lag)

    # --- L0: time windows ----------------------------------------------------------
    def _tick_windows(self) -> list[Incident]:
        now = self._clock.now()
        due: set[str] = set()
        for dataset, start in sorted(self._next_window.items()):
            spec = self._catalog.spec(dataset)
            assert spec.batch is not None
            grain = spec.batch.grain
            while start + grain + self.config.settle <= now:
                batch = BatchRef(
                    batch_id=_window_id(start), window_start=start, window_end=start + grain
                )
                self._monitor.observe(dataset, spec, batch, freshness_lag=None)
                due.add(batch.batch_id)
                start += grain
            self._next_window[dataset] = start
        return [incident for batch_id in sorted(due) for incident in self._classify(batch_id)]

    # --- Classification ------------------------------------------------------------
    def _classify(self, batch_id: str) -> list[Incident]:
        now = self._clock.now()
        lineage = self._store.lineage() if self.level.has_lineage else LineageGraph()
        incidents = classify(
            batch_id,
            self._store.findings_for_batch(batch_id),
            lineage=lineage,
            catalog=self._catalog,
            level=self.level,
        )
        recent = self._store.recent_incidents(since=now - self.config.dedup_window)
        fresh, continued = split_ongoing(incidents, recent)
        for continuation in continued:
            existing = continuation.existing
            if existing.batch_id != batch_id:
                self._store.mark_ongoing(existing.incident_id, batch_id, now)
                continue
            revised = _revise(existing, continuation.new)
            if revised is None:
                continue
            self._store.update_incident(revised, now)
            if revised.revision > existing.revision and self._on_incident is not None:
                self._on_incident(revised)
        taken = {incident.incident_id for incident in recent}
        opened = []
        for incident in fresh:
            incident = _unique_id(incident, taken)
            taken.add(incident.incident_id)
            self._store.save_incident(incident, now)
            opened.append(incident)
            if self._on_incident is not None:
                self._on_incident(incident)
        return opened


def _revise(existing: Incident, new: Incident) -> Incident | None:
    """Merge a re-classification of the same batch into the incident; ``None`` if nothing
    new was found. The revision number moves only when the origin's findings change:
    late data downstream of the origin does not warrant a new diagnosis."""
    known = {f.finding_id for f in existing.findings}
    added = [f for f in new.findings if f.finding_id not in known]
    if not added:
        return None
    merged = {f.finding_id: f for f in existing.findings} | {f.finding_id: f for f in new.findings}
    origin_changed = any(f.dataset == existing.origin_dataset for f in added)
    return existing.model_copy(
        update={
            "findings": list(merged.values()),
            "blast_radius": sorted({*existing.blast_radius, *new.blast_radius}),
            "revision": existing.revision + 1 if origin_changed else existing.revision,
        }
    )


def _first_producer(runs: Sequence[PipelineRun], dataset: str) -> PipelineRun | None:
    return next((run for run in runs if any(o.dataset == dataset for o in run.outputs)), None)


def _unique_id(incident: Incident, taken: set[str]) -> Incident:
    if incident.incident_id not in taken:
        return incident
    n = 2
    while f"{incident.incident_id}#{n}" in taken:
        n += 1
    return incident.model_copy(update={"incident_id": f"{incident.incident_id}#{n}"})


def _floor(moment: datetime, grain: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=moment.tzinfo)
    return epoch + ((moment - epoch) // grain) * grain


def _window_id(start: datetime) -> str:
    return "w" + start.strftime("%Y%m%dT%H%M")
