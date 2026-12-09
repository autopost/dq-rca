from dq_rca.classification import classify, split_ongoing
from dq_rca.domain import (
    Catalog,
    CheckKind,
    DatasetSpec,
    Finding,
    IntegrationLevel,
    LineageEdge,
    LineageGraph,
    Severity,
    Tier,
)
from tests.factories import make_finding

LINEAGE = LineageGraph(
    LineageEdge(upstream=u, downstream=d, job_name="job")
    for u, d in [
        ("src.orders_service", "raw.orders"),
        ("src.payments_api", "raw.payments"),
        ("raw.orders", "staging.orders_enriched"),
        ("raw.payments", "staging.orders_enriched"),
        ("staging.orders_enriched", "mart.daily_revenue"),
        ("staging.orders_enriched", "mart.customer_segments"),
    ]
)
CATALOG = Catalog(
    datasets={
        "mart.daily_revenue": DatasetSpec(owner="finance", tier=Tier.TIER_1),
        "mart.customer_segments": DatasetSpec(owner="marketing", tier=Tier.TIER_2),
    }
)


def finding(dataset: str, check: CheckKind = CheckKind.NULL_RATE, score: float = 10) -> Finding:
    return make_finding(dataset, finding_id=f"{dataset}/{check.value}", check=check, score=score)


def run(findings: list[Finding], level: IntegrationLevel = IntegrationLevel.L1) -> list:  # type: ignore[type-arg]
    return classify("b0031", findings, lineage=LINEAGE, catalog=CATALOG, level=level)


def test_cascade_becomes_one_incident_at_the_most_upstream_dataset() -> None:
    [incident] = run(
        [
            finding("mart.customer_segments", CheckKind.VOLUME, score=17),
            finding("staging.orders_enriched", score=200),
            finding("raw.orders", CheckKind.SCHEMA_DRIFT),
            finding("raw.orders", score=200),
        ]
    )
    assert incident.origin_dataset == "raw.orders"
    assert incident.anomaly_type is CheckKind.SCHEMA_DRIFT
    assert incident.effective_tier is Tier.TIER_1
    assert incident.blast_radius == [
        "mart.customer_segments",
        "mart.daily_revenue",
        "staging.orders_enriched",
    ]
    # tier-1 at risk and a tier-2 consumer already affected
    assert incident.severity is Severity.SEV1


def test_siblings_without_a_shared_symptom_stay_separate() -> None:
    incidents = run([finding("raw.orders"), finding("raw.payments")])
    assert sorted(i.origin_dataset for i in incidents) == ["raw.orders", "raw.payments"]


def test_contained_upstream_problem_is_less_severe() -> None:
    [incident] = run([finding("raw.payments")])
    assert incident.effective_tier is Tier.TIER_1
    assert incident.severity is Severity.SEV2


def test_tie_between_roots_goes_to_the_highest_score_and_is_explained() -> None:
    [incident] = run(
        [
            finding("raw.orders", score=5),
            finding("raw.payments", CheckKind.FRESHNESS, score=50),
            finding("staging.orders_enriched", score=20),
        ]
    )
    assert incident.origin_dataset == "raw.payments"
    assert "raw.orders" in incident.severity_rationale


def test_l0_emits_one_incident_per_dataset_marked_possibly_related() -> None:
    incidents = run(
        [finding("raw.orders"), finding("mart.customer_segments", CheckKind.VOLUME)],
        level=IntegrationLevel.L0,
    )
    assert len(incidents) == 2
    raw = next(i for i in incidents if i.origin_dataset == "raw.orders")
    assert raw.effective_tier is Tier.TIER_3
    assert raw.severity is Severity.SEV4
    assert raw.blast_radius == []
    assert raw.possibly_related == ["inc:b0031:mart.customer_segments"]


def test_persistent_anomaly_continues_the_open_incident() -> None:
    [first] = run([finding("raw.orders"), finding("raw.orders", CheckKind.SCHEMA_DRIFT)])
    later = classify(
        "b0032",
        [finding("raw.orders")],
        lineage=LINEAGE,
        catalog=CATALOG,
        level=IntegrationLevel.L1,
    )
    fresh, continued = split_ongoing(later, [first])
    assert fresh == []
    assert continued[0].existing is first


def test_different_anomaly_at_the_same_origin_opens_a_new_incident() -> None:
    [first] = run([finding("raw.orders")])
    later = classify(
        "b0032",
        [finding("raw.orders", CheckKind.VOLUME)],
        lineage=LINEAGE,
        catalog=CATALOG,
        level=IntegrationLevel.L1,
    )
    fresh, continued = split_ongoing(later, [first])
    assert len(fresh) == 1
    assert continued == []
