from dq_rca.domain import (
    ActionKind,
    CheckKind,
    HumanRequest,
    HumanRequestKind,
    Incident,
    IncidentReport,
    IncidentStatus,
    IntegrationLevel,
    RemediationAction,
    RemediationPhase,
    RemediationPlan,
    Risk,
    Severity,
    Tier,
)
from dq_rca.reporting.markdown import render_markdown
from tests.factories import make_finding

INCIDENT = Incident(
    incident_id="inc:b0031:raw.orders",
    batch_id="b0031",
    integration_level=IntegrationLevel.L2,
    findings=[make_finding("raw.orders", check=CheckKind.NULL_RATE)],
    origin_dataset="raw.orders",
    anomaly_type=CheckKind.NULL_RATE,
    severity=Severity.SEV1,
    effective_tier=Tier.TIER_1,
    severity_rationale="tier-1 consumer affected",
)


def test_plan_is_rendered_by_phase_with_sql_blocks() -> None:
    plan = RemediationPlan(
        incident_id=INCIDENT.incident_id,
        summary="Restore customer_id.",
        actions=[
            RemediationAction(
                phase=RemediationPhase.CORRECTION,
                kind=ActionKind.SQL,
                title="Backfill",
                target_dataset="raw.orders",
                artifact="UPDATE raw.orders\nSET customer_id = cust_id",
                rationale="Repair the batch.",
                risk=Risk.MEDIUM,
                reversible=False,
            )
        ],
    )
    text = render_markdown(
        IncidentReport(
            incident=INCIDENT, status=IncidentStatus.PROPOSED, plan=plan, plan_approved=True
        )
    )
    assert "## Remediation plan (approved by a human)" in text
    assert "### Correction" in text
    assert "   ```sql\n   UPDATE raw.orders\n   SET customer_id = cust_id\n   ```" in text


def test_waiting_report_shows_the_question() -> None:
    request = HumanRequest(
        incident_id=INCIDENT.incident_id, kind=HumanRequestKind.CONTEXT, question="Any deploy?"
    )
    text = render_markdown(
        IncidentReport(
            incident=INCIDENT, status=IncidentStatus.AWAITING_HUMAN, pending_request=request
        )
    )
    assert "## Waiting for a human (context)\n\nAny deploy?" in text
