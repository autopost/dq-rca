from collections.abc import Sequence
from typing import Protocol

from dq_rca.domain import DatasetProfile, IncidentReport, LineageGraph


class StateStore(Protocol):
    """DQ-RCA's own state and its read model of observed metadata.

    Unlike the other ports this is not an integration point: it is DQ-RCA's
    persistence. The interface grows with the build steps; it is kept to what the
    current steps use.
    """

    def save_profile(self, profile: DatasetProfile) -> None: ...

    def recent_profiles(self, dataset: str, limit: int) -> Sequence[DatasetProfile]:
        """Most recent profiles of ``dataset``, newest first; the baseline window."""
        ...

    def lineage(self) -> LineageGraph:
        """Lineage derived from ingested run events; empty at integration level L0."""
        ...

    def save_report(self, report: IncidentReport) -> None: ...
