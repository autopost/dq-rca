"""``ChangeEventSource`` for the demo: reads ``meta.change_log``.

A real deployment would read GitHub/GitLab deployments, Flyway or ArgoCD history; the
shape is the same: who changed what, when, to which version.
"""

from collections.abc import Sequence
from datetime import datetime

from psycopg import Connection

from dq_rca.domain import ChangeEvent


class NativeChangeEventSource:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def fetch_changes(self, since: datetime, until: datetime) -> Sequence[ChangeEvent]:
        rows = self._conn.execute(
            "SELECT change_id, kind, target, description, version, author, occurred_at "
            "FROM meta.change_log WHERE occurred_at >= %s AND occurred_at <= %s "
            "ORDER BY occurred_at, change_id",
            (since, until),
        ).fetchall()
        return [
            ChangeEvent(
                change_id=change_id,
                kind=kind,
                target=target,
                description=description,
                version=version,
                author=author,
                occurred_at=occurred_at,
            )
            for change_id, kind, target, description, version, author, occurred_at in rows
        ]
