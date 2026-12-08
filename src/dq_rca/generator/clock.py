"""Simulated time (ADR-0016).

Batch ``n`` covers the window ``[start + n * grain, start + (n + 1) * grain)``. All
timestamps the simulation writes come from this clock, never from the wall clock, so a
run is deterministic and a day of hourly batches is generated in seconds.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

DEFAULT_START = datetime(2026, 3, 2, tzinfo=UTC)


@dataclass(frozen=True)
class SimClock:
    start: datetime = DEFAULT_START
    grain: timedelta = timedelta(hours=1)

    def window_start(self, batch: int) -> datetime:
        return self.start + batch * self.grain

    def window_end(self, batch: int) -> datetime:
        return self.window_start(batch + 1)

    @staticmethod
    def batch_id(batch: int) -> str:
        return f"b{batch:04d}"
