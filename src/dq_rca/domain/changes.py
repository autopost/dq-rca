"""Change events: candidate root causes (deploys, migrations, configuration changes)."""

from datetime import datetime
from enum import StrEnum

from dq_rca.domain._base import DomainModel


class ChangeKind(StrEnum):
    DEPLOY = "deploy"
    SCHEMA_MIGRATION = "schema_migration"
    CONFIG_CHANGE = "config_change"
    INFRA_CHANGE = "infra_change"


class ChangeEvent(DomainModel):
    change_id: str
    kind: ChangeKind
    target: str
    """Service, job or dataset that changed."""
    description: str
    version: str | None = None
    author: str | None = None
    occurred_at: datetime
