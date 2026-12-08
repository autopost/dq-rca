from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

from dq_rca.domain import ChangeEvent


class ChangeEventSource(Protocol):
    """Deployments, migrations and configuration changes in a time window.

    Implementations: synthetic (demo); GitHub/GitLab deployments, Flyway, ArgoCD
    (documented).
    """

    def fetch_changes(self, since: datetime, until: datetime) -> Iterable[ChangeEvent]: ...
