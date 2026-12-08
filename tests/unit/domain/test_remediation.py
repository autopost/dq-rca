import pytest
from pydantic import ValidationError

from dq_rca.domain import ActionKind, RemediationAction, RemediationPhase, RemediationPlan, Risk


def action(phase: RemediationPhase, kind: ActionKind) -> RemediationAction:
    return RemediationAction(
        phase=phase,
        kind=kind,
        title=f"{phase} {kind}",
        artifact="...",
        rationale="...",
        risk=Risk.LOW,
        reversible=True,
    )


def test_plan_without_correction_or_escalation_is_rejected() -> None:
    with pytest.raises(ValidationError, match="correction or an escalation"):
        RemediationPlan(
            incident_id="inc-1",
            summary="...",
            actions=[action(RemediationPhase.CONTAINMENT, ActionKind.SQL)],
        )


def test_escalation_is_an_acceptable_outcome() -> None:
    plan = RemediationPlan(
        incident_id="inc-1",
        summary="...",
        actions=[action(RemediationPhase.CONTAINMENT, ActionKind.ESCALATION)],
    )
    assert plan.actions_in(RemediationPhase.CORRECTION) == []


def test_sql_actions_include_backfills() -> None:
    plan = RemediationPlan(
        incident_id="inc-1",
        summary="...",
        actions=[
            action(RemediationPhase.CONTAINMENT, ActionKind.CONFIG),
            action(RemediationPhase.CORRECTION, ActionKind.SQL),
            action(RemediationPhase.CORRECTION, ActionKind.BACKFILL),
            action(RemediationPhase.PREVENTION, ActionKind.CHECK),
        ],
    )
    assert [a.kind for a in plan.sql_actions()] == [ActionKind.SQL, ActionKind.BACKFILL]
