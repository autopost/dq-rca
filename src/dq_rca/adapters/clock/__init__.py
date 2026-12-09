"""``Clock`` implementations: system clock (live) and manual clock (replay, tests)."""

from dataclasses import dataclass
from datetime import UTC, datetime


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass
class ManualClock:
    """Advanced explicitly; the eval harness moves it in lockstep with the simulation."""

    current: datetime

    def now(self) -> datetime:
        return self.current

    def set(self, value: datetime) -> None:
        if value < self.current:
            raise ValueError("a clock does not move backwards")
        self.current = value
