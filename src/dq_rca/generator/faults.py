"""Fault catalog: each fault is injected where it happens in reality (ADR-0016).

- **Source faults** change what a source system delivers (``deliver``).
- **Runner faults** change when and how often a load runs (``load_offsets``).
- **Job faults** replace a transformation with a buggy release (``statement``).

Downstream symptoms are never injected: they emerge as the pipeline processes the
faulty batch, and the runner records the schema each run observes.
"""

from datetime import timedelta
from typing import Any, ClassVar, Literal

from dq_rca.generator.jobs import (
    JOB_PRODUCING,
    ORDERS_ENRICHED_COLUMNS,
    SOURCE_OF,
    Statement,
    orders_enriched_statement,
)
from dq_rca.generator.shop import REGIONS, Record

ChangeTiming = Literal["before_window", "within_window"]


class Fault:
    """Base fault: active from ``at_batch`` for ``duration`` batches (``None``: persists)."""

    name: ClassVar[str]
    default_duration: ClassVar[int | None] = None
    change_timing: ClassVar[ChangeTiming] = "before_window"
    """When the causal change lands: before the faulty window (source releases) or inside
    it, between two runs of the affected job (job releases)."""

    def __init__(self, target: str, params: dict[str, Any], at_batch: int) -> None:
        self.target = target
        self.params = params
        self.at_batch = at_batch
        self.duration = int(params["duration"]) if "duration" in params else self.default_duration
        self._validate()

    def _validate(self) -> None:
        if self.target not in SOURCE_OF:
            raise ValueError(f"{self.name} targets a loaded dataset, got {self.target!r}")

    def active(self, batch: int) -> bool:
        if batch < self.at_batch:
            return False
        return self.duration is None or batch < self.at_batch + self.duration

    def deliver(self, dataset: str, records: list[Record]) -> list[Record]:
        return records

    def load_offsets(self, dataset: str, offsets: list[timedelta]) -> list[timedelta]:
        return offsets

    def statement(self, job: str) -> Statement | None:
        return None


class RenameColumn(Fault):
    """The source renames a field; the loader lands it as a new column (schema evolution)
    and the old column stays empty."""

    name = "rename_column"

    def deliver(self, dataset: str, records: list[Record]) -> list[Record]:
        if dataset != self.target:
            return records
        old, new = self.params["from"], self.params["to"]
        return [{(new if key == old else key): value for key, value in r.items()} for r in records]


class ScaleField(Fault):
    """The source changes the unit of a numeric field, e.g. euros to cents (``factor: 100``)."""

    name = "scale_field"

    def deliver(self, dataset: str, records: list[Record]) -> list[Record]:
        if dataset != self.target:
            return records
        field, factor = self.params["field"], self.params["factor"]
        return [{**r, field: r[field] * factor} for r in records]


class DropRegion(Fault):
    """A regional partner feed is down: the source stops delivering one region's orders."""

    name = "drop_region"
    default_duration = 1

    def _validate(self) -> None:
        if self.target != "raw.orders":
            raise ValueError(f"{self.name} applies to raw.orders, got {self.target!r}")
        if self.params["region"] not in REGIONS:
            raise ValueError(f"unknown region {self.params['region']!r}")

    def deliver(self, dataset: str, records: list[Record]) -> list[Record]:
        if dataset != self.target:
            return records
        down = REGIONS[self.params["region"]]
        return [r for r in records if r["country"] not in down]


class RerunLoad(Fault):
    """The load job is re-run for the same batch without deduplication."""

    name = "rerun_load"
    default_duration = 1
    rerun_after: ClassVar[timedelta] = timedelta(minutes=3)

    def load_offsets(self, dataset: str, offsets: list[timedelta]) -> list[timedelta]:
        if dataset != self.target:
            return offsets
        return [*offsets, offsets[-1] + self.rerun_after]


class DelayLoad(Fault):
    """The source delivers the batch late; downstream jobs run on schedule without it."""

    name = "delay_load"
    default_duration = 1

    def load_offsets(self, dataset: str, offsets: list[timedelta]) -> list[timedelta]:
        if dataset != self.target:
            return offsets
        delay = timedelta(hours=float(self.params["delay_hours"]))
        return [offset + delay for offset in offsets]


class NullifyColumn(Fault):
    """A transformation release loses a column for a share of the rows (mapping bug)."""

    name = "nullify_column"
    change_timing = "within_window"

    def _validate(self) -> None:
        if self.target != "staging.orders_enriched":
            raise ValueError(f"{self.name} applies to staging.orders_enriched")
        if self.params["column"] not in ORDERS_ENRICHED_COLUMNS:
            raise ValueError(f"unknown column {self.params['column']!r}")

    def statement(self, job: str) -> Statement | None:
        if job != JOB_PRODUCING[self.target]:
            return None
        return orders_enriched_statement((self.params["column"], float(self.params["rate"])))


FAULTS: dict[str, type[Fault]] = {
    fault.name: fault
    for fault in (RenameColumn, ScaleField, DropRegion, RerunLoad, DelayLoad, NullifyColumn)
}
