"""Monitor: profile one dataset batch, run declared and learned checks, store the result."""

from collections.abc import Sequence
from datetime import timedelta

from dq_rca.detection.config import DetectionConfig
from dq_rca.detection.declared import declared_findings
from dq_rca.detection.learned import learned_findings, missing_output_finding
from dq_rca.domain import BatchRef, DatasetProfile, DatasetSpec, Finding
from dq_rca.ports import Clock, StateStore, WarehouseProfiler


class Monitor:
    def __init__(
        self,
        profiler: WarehouseProfiler,
        store: StateStore,
        clock: Clock,
        config: DetectionConfig | None = None,
    ) -> None:
        self._profiler = profiler
        self._store = store
        self._clock = clock
        self.config = config or DetectionConfig()

    def observe(
        self,
        dataset: str,
        spec: DatasetSpec,
        batch: BatchRef,
        freshness_lag: timedelta | None,
    ) -> list[Finding]:
        """Profile the batch and check it. Re-observing a batch replaces its findings."""
        profile = self._profiler.profile(dataset, spec, batch)
        if freshness_lag is None and profile.latest_record_at is not None:
            freshness_lag = profile.profiled_at - profile.latest_record_at
        profile = profile.model_copy(update={"freshness_lag": freshness_lag})

        baseline = self._baseline(dataset, batch.batch_id)
        findings = declared_findings(profile, spec) + learned_findings(
            profile, baseline, self.config
        )
        self._store.save_profile(profile)
        self._store.replace_findings(dataset, batch.batch_id, findings, self._clock.now())
        return findings

    def report_missing(self, dataset: str, batch_id: str, waited: timedelta) -> list[Finding]:
        """Record that ``dataset`` has produced nothing for ``batch_id`` after ``waited``."""
        finding = missing_output_finding(
            dataset, batch_id, waited, self._baseline(dataset, batch_id), self.config
        )
        findings = [finding] if finding else []
        self._store.replace_findings(dataset, batch_id, findings, self._clock.now())
        return findings

    def _baseline(self, dataset: str, batch_id: str) -> Sequence[DatasetProfile]:
        return self._store.recent_profiles(
            dataset, self.config.baseline_window, exclude_batch=batch_id
        )
