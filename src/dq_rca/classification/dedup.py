"""Persistent anomalies: attach to an open incident instead of opening a new one (P7).

A new incident continues an open one when both share an origin and at least one
finding signature (dataset, check, column) at that origin. A persistent rename yields
the same null-rate finding on ``customer_id`` batch after batch, even though the schema
drift itself is visible only in the first batch.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from dq_rca.domain import CheckKind, Incident

Signature = tuple[str, CheckKind, str | None]


@dataclass(frozen=True)
class Continuation:
    existing: Incident
    new: Incident


def split_ongoing(
    incidents: Sequence[Incident], open_incidents: Sequence[Incident]
) -> tuple[list[Incident], list[Continuation]]:
    """Return (incidents to open, continuations of open incidents)."""
    fresh: list[Incident] = []
    continued: list[Continuation] = []
    for incident in incidents:
        match = next((o for o in open_incidents if _continues(incident, o)), None)
        if match is None:
            fresh.append(incident)
        else:
            continued.append(Continuation(existing=match, new=incident))
    return fresh, continued


def _continues(new: Incident, existing: Incident) -> bool:
    if new.origin_dataset != existing.origin_dataset:
        return False
    return bool(_origin_signatures(new) & _origin_signatures(existing))


def _origin_signatures(incident: Incident) -> set[Signature]:
    return {
        (f.dataset, f.check, f.column)
        for f in incident.findings
        if f.dataset == incident.origin_dataset
    }
