from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

from dq_rca.domain import PipelineRun


class RunEventSource(Protocol):
    """Pipeline run events in the canonical, OpenLineage-shaped model (ADR-0010).

    Pull-based: DQ-RCA asks for runs since a point in time. Implementations: native
    runner (demo), dbt artifacts (stretch), OpenLineage event files (documented).
    """

    def fetch_runs(self, since: datetime) -> Iterable[PipelineRun]: ...
