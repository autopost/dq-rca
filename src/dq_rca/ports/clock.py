from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """Current time. DQ-RCA never calls ``datetime.now()`` directly (ADR-0016).

    Implementations: system clock (live), manual clock advanced by the eval harness in
    lockstep with the simulated pipeline (ADR-0017).
    """

    def now(self) -> datetime: ...
