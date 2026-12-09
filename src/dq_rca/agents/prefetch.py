"""Deterministic prefetch: the context every incident needs, before the LLM is called.

What is loaded depends on the integration level (docs/integration.md):

- always: the incident's findings, catalog entries of affected datasets, and the
  recent history of the metrics the origin's findings are about;
- L1+: the lineage around the origin, and the runs of the batch that touched the
  affected datasets, each compared with the previous run of the same job;
- L2+: **every** change event in the lookback window, each labelled with where its
  target sits relative to the incident's lineage. Off-path changes are included on
  purpose: ruling them out is part of the diagnosis (ADR-0003, A4).
"""

from dataclasses import dataclass
from datetime import timedelta

from dq_rca.agents.evidence import (
    catalog_evidence,
    change_evidence,
    finding_evidence,
    lineage_evidence,
    profile_history_evidence,
    run_evidence,
)
from dq_rca.domain import Catalog, Evidence, Incident, LineageGraph
from dq_rca.ports import ChangeEventSource, Clock, StateStore

HISTORY_BATCHES = 8
MAX_HISTORIES = 4


@dataclass(frozen=True)
class PrefetchSources:
    store: StateStore
    catalog: Catalog
    clock: Clock
    changes: ChangeEventSource | None = None
    change_window: timedelta = timedelta(hours=12)


def prefetch(incident: Incident, sources: PrefetchSources) -> list[Evidence]:
    level = incident.integration_level
    store, catalog = sources.store, sources.catalog
    evidence = [finding_evidence(f) for f in incident.findings]
    affected = sorted(incident.affected_datasets)
    evidence += [catalog_evidence(d, catalog.spec(d), catalog.is_declared(d)) for d in affected]
    evidence += _histories(incident, store)

    lineage = store.lineage() if level.has_lineage else LineageGraph()
    if level.has_lineage:
        evidence.append(lineage_evidence(incident.origin_dataset, lineage))
        for run in store.runs_for_batch(incident.batch_id):
            touched = {io.dataset for io in [*run.inputs, *run.outputs]}
            if touched & set(affected):
                evidence.append(run_evidence(run, store.previous_run(run.job_name, run.started_at)))

    if level.has_change_events and sources.changes is not None:
        now = sources.clock.now()
        for change in sources.changes.fetch_changes(now - sources.change_window, now):
            relation = change_relation(change.target, incident.origin_dataset, lineage)
            evidence.append(change_evidence(change, relation))
    return evidence


def change_relation(target: str, origin: str, lineage: LineageGraph) -> str:
    """Where a change's target sits relative to the incident's origin.

    A target is a dataset or a job; a job is placed by the datasets it writes.
    """
    upstream = lineage.upstream(origin)
    downstream = lineage.downstream(origin)
    if target == origin:
        return "the origin dataset itself"
    if target in upstream:
        return "upstream of the origin"
    if target in downstream:
        return "downstream of the origin"
    outputs = {e.downstream for e in lineage.edges if e.job_name == target}
    if origin in outputs:
        return "job that writes the origin dataset"
    if outputs & upstream:
        return "job upstream of the origin"
    if outputs & downstream:
        return "job downstream of the origin"
    return "not in the lineage of the origin"


def _histories(incident: Incident, store: StateStore) -> list[Evidence]:
    """Metric history for the origin's findings: one item per (dataset, column)."""
    subjects: list[tuple[str, str | None]] = []
    for finding in incident.findings:
        subject = (finding.dataset, finding.column)
        if finding.dataset == incident.origin_dataset and subject not in subjects:
            subjects.append(subject)
    evidence = []
    for dataset, column in subjects[:MAX_HISTORIES]:
        profiles = store.recent_profiles(dataset, HISTORY_BATCHES)
        if profiles:
            evidence.append(profile_history_evidence(dataset, column, profiles))
    return evidence
