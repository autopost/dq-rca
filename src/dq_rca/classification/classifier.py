"""Anomaly-Classifier: findings of one batch -> incidents (ADR-0002).

Correlation (L1+): two datasets with findings belong to the same incident when one is
upstream of the other in the lineage. Siblings (two inputs of the same job) stay
separate unless a common descendant links them through its own findings. The origin
is the most upstream dataset of the group; a tie goes to the highest score and the
other candidates are named in the rationale, so the Diagnoser can resolve it.

At L0 there is no lineage: one incident per dataset, cross-referenced as
``possibly_related``, with severity from the declared tier only.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence

from dq_rca.domain import (
    Catalog,
    CheckKind,
    Finding,
    Incident,
    IntegrationLevel,
    LineageGraph,
    Severity,
    Tier,
)

SEVERITY: dict[tuple[Tier, bool], Severity] = {
    (Tier.TIER_1, True): Severity.SEV1,
    (Tier.TIER_1, False): Severity.SEV2,
    (Tier.TIER_2, True): Severity.SEV2,
    (Tier.TIER_2, False): Severity.SEV3,
    (Tier.TIER_3, True): Severity.SEV3,
    (Tier.TIER_3, False): Severity.SEV4,
}
"""(effective tier, a consumer-facing dataset is already affected) -> severity (P8)."""

CONSUMER_TIERS = frozenset({Tier.TIER_1, Tier.TIER_2})

ANOMALY_PRECEDENCE: tuple[CheckKind, ...] = (
    CheckKind.SCHEMA_DRIFT,
    CheckKind.FRESHNESS,
    CheckKind.VOLUME,
    CheckKind.UNIQUENESS,
    CheckKind.NULL_RATE,
    CheckKind.DISTRIBUTION,
    CheckKind.RANGE,
    CheckKind.OUTLIER,
)
"""How an incident is labelled from its origin's findings: structural and arrival
problems explain content anomalies, not the other way round."""


def classify(
    batch_id: str,
    findings: Sequence[Finding],
    *,
    lineage: LineageGraph,
    catalog: Catalog,
    level: IntegrationLevel,
) -> list[Incident]:
    by_dataset: defaultdict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        by_dataset[finding.dataset].append(finding)
    if not by_dataset:
        return []

    use_lineage = level.has_lineage and not lineage.is_empty
    groups = _correlate(by_dataset, lineage) if use_lineage else [[d] for d in sorted(by_dataset)]
    incidents = [
        _incident(batch_id, group, by_dataset, lineage if use_lineage else None, catalog, level)
        for group in groups
    ]
    if not use_lineage and len(incidents) > 1:
        ids = [incident.incident_id for incident in incidents]
        incidents = [
            incident.model_copy(
                update={"possibly_related": [i for i in ids if i != incident.incident_id]}
            )
            for incident in incidents
        ]
    return incidents


def _correlate(by_dataset: dict[str, list[Finding]], lineage: LineageGraph) -> list[list[str]]:
    datasets = sorted(by_dataset)
    parent = {dataset: dataset for dataset in datasets}

    def root(dataset: str) -> str:
        while parent[dataset] != dataset:
            parent[dataset] = parent[parent[dataset]]
            dataset = parent[dataset]
        return dataset

    for i, a in enumerate(datasets):
        for b in datasets[i + 1 :]:
            if lineage.is_connected(a, b):
                parent[root(a)] = root(b)

    groups: defaultdict[str, list[str]] = defaultdict(list)
    for dataset in datasets:
        groups[root(dataset)].append(dataset)
    return sorted(groups.values())


def _incident(
    batch_id: str,
    group: list[str],
    by_dataset: dict[str, list[Finding]],
    lineage: LineageGraph | None,
    catalog: Catalog,
    level: IntegrationLevel,
) -> Incident:
    candidates = lineage.most_upstream(group) if lineage else set(group)
    origin = max(sorted(candidates), key=lambda d: _top_score(by_dataset[d]))
    blast_radius = sorted(lineage.downstream(origin)) if lineage else []
    effective_tier = Tier.most_critical(catalog.spec(d).tier for d in [origin, *blast_radius])
    affected_consumers = sorted(d for d in group if catalog.spec(d).tier in CONSUMER_TIERS)
    severity = SEVERITY[(effective_tier, bool(affected_consumers))]
    findings = sorted(
        (f for d in group for f in by_dataset[d]), key=lambda f: (-f.score, f.finding_id)
    )
    return Incident(
        incident_id=f"inc:{batch_id}:{origin}",
        batch_id=batch_id,
        integration_level=level,
        findings=findings,
        origin_dataset=origin,
        anomaly_type=_anomaly_type(by_dataset[origin]),
        severity=severity,
        effective_tier=effective_tier,
        blast_radius=blast_radius,
        severity_rationale=_rationale(
            origin,
            sorted(candidates - {origin}),
            effective_tier,
            affected_consumers,
            severity,
            lineage is not None,
            catalog,
        ),
    )


def _top_score(findings: Iterable[Finding]) -> float:
    return max(finding.score for finding in findings)


def _anomaly_type(findings: Sequence[Finding]) -> CheckKind:
    kinds = {finding.check for finding in findings}
    return next(kind for kind in ANOMALY_PRECEDENCE if kind in kinds)


def _rationale(
    origin: str,
    other_roots: list[str],
    effective_tier: Tier,
    affected_consumers: list[str],
    severity: Severity,
    with_lineage: bool,
    catalog: Catalog,
) -> str:
    declared = catalog.spec(origin).tier
    parts = [f"Origin {origin} (declared {declared.value})."]
    if other_roots:
        parts.append(f"Other upstream candidates: {', '.join(other_roots)}.")
    if with_lineage:
        parts.append(f"Effective tier {effective_tier.value} over its downstream datasets.")
    else:
        parts.append("No lineage (L0): effective tier is the declared tier.")
    if affected_consumers:
        parts.append(f"Consumer-facing datasets already affected: {', '.join(affected_consumers)}.")
    else:
        parts.append("No consumer-facing dataset affected yet.")
    parts.append(f"Severity {severity.value}.")
    return " ".join(parts)
