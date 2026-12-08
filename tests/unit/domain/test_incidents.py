import pytest
from pydantic import ValidationError

from dq_rca.domain import CheckKind, Incident, IntegrationLevel, Severity, Tier
from tests.factories import make_finding


def make_incident(origin: str) -> Incident:
    return Incident(
        incident_id="inc-1",
        batch_id="b31",
        integration_level=IntegrationLevel.L1,
        findings=[make_finding("raw.orders"), make_finding("staging.orders_enriched")],
        origin_dataset=origin,
        anomaly_type=CheckKind.NULL_RATE,
        severity=Severity.SEV1,
        effective_tier=Tier.TIER_1,
        severity_rationale="tier-1 consumer mart.daily_revenue in blast radius",
    )


def test_origin_must_have_a_finding() -> None:
    with pytest.raises(ValidationError, match="has no finding"):
        make_incident(origin="mart.daily_revenue")


def test_affected_datasets() -> None:
    incident = make_incident(origin="raw.orders")
    assert incident.affected_datasets == {"raw.orders", "staging.orders_enriched"}


def test_integration_level_capabilities() -> None:
    assert not IntegrationLevel.L0.has_lineage
    assert IntegrationLevel.L1.has_lineage
    assert not IntegrationLevel.L1.has_change_events
    assert IntegrationLevel.L2.has_change_events
