import pytest

from dq_rca.agents.sql_policy import (
    downgrade,
    normalize,
    statement_problems,
    validate_plan,
    writes,
)
from dq_rca.domain import (
    ActionKind,
    RemediationAction,
    RemediationPhase,
    RemediationPlan,
    Risk,
)
from dq_rca.ports import ExplainResult


class PlanEverything:
    """Plans each statement as the write its first keyword suggests."""

    def explain(self, statement: str) -> ExplainResult:
        keyword = statement.split()[0].capitalize()
        return ExplainResult(plan=[f"{keyword} on raw.orders  (cost=0.29..24.77 rows=0)"])


def action(phase: RemediationPhase, kind: ActionKind, artifact: str) -> RemediationAction:
    return RemediationAction(
        phase=phase,
        kind=kind,
        title="t",
        artifact=artifact,
        rationale="r",
        risk=Risk.LOW,
        reversible=True,
    )


CONTAIN = action(RemediationPhase.CONTAINMENT, ActionKind.CONFIG, "pause the job")
UPDATE = action(
    RemediationPhase.CORRECTION, ActionKind.SQL, "UPDATE raw.orders SET x = 1 WHERE batch_id = 'b'"
)


def plan(*actions: RemediationAction) -> RemediationPlan:
    return RemediationPlan(incident_id="i", summary="s", actions=list(actions))


def test_normalize_strips_comments_and_trailing_semicolons() -> None:
    assert normalize("-- fix\n/* a */ SELECT 1 ;;\n") == "SELECT 1"


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        ("SELECT 1; DROP TABLE raw.orders", "more than one statement"),
        ("DROP TABLE raw.orders", "DROP statements are not allowed"),
        ("ALTER TABLE raw.orders ADD COLUMN x int", "ALTER statements are not allowed"),
        ("TRUNCATE raw.orders", "TRUNCATE statements are not allowed"),
        ("-- only a comment", "not a SQL statement"),
    ],
)
def test_statement_policy_rejects(statement: str, problem: str) -> None:
    assert problem in statement_problems(statement)[0]


@pytest.mark.parametrize(
    "statement",
    ["SELECT 1", "with x as (select 1) select * from x", "INSERT INTO a SELECT 1", "DELETE FROM a"],
)
def test_statement_policy_allows(statement: str) -> None:
    assert statement_problems(statement) == []


def test_writes_are_read_from_the_plan_including_ctes() -> None:
    plan_lines = [
        "Aggregate  (cost=8.33..8.34 rows=1 width=8)",
        "  CTE d",
        "    ->  Delete on raw.orders  (cost=0.29..8.30 rows=1 width=6)",
        "          ->  Index Scan using orders_batch_id_idx on raw.orders",
    ]
    assert writes(plan_lines) == [("delete", "raw.orders")]


def test_rewrite_needs_containment() -> None:
    result = validate_plan(plan(UPDATE), PlanEverything())
    assert not result.ok
    assert "no containment action" in result.problems()[0]
    assert result.failing == {0: ["rewrites data without containment"]}

    assert validate_plan(plan(CONTAIN, UPDATE), PlanEverything()).ok


def test_checked_actions_say_what_they_would_write() -> None:
    result = validate_plan(plan(CONTAIN, UPDATE), PlanEverything())
    assert result.checked == {1: "update on raw.orders"}


def test_without_a_validator_sql_cannot_pass() -> None:
    result = validate_plan(plan(CONTAIN, UPDATE), None)
    assert "no SQL validator" in result.failing[1][0]


def test_downgrade_keeps_the_sql_and_the_reasons_for_a_human() -> None:
    ddl = action(RemediationPhase.CORRECTION, ActionKind.SQL, "DROP TABLE raw.orders")
    original = plan(CONTAIN, ddl)
    downgraded = downgrade(original, validate_plan(original, PlanEverything()))

    escalated = downgraded.actions[1]
    assert escalated.kind is ActionKind.ESCALATION
    assert escalated.artifact.endswith("DROP TABLE raw.orders")
    assert "DROP statements are not allowed" in escalated.artifact
    assert downgraded.actions[0] == CONTAIN
