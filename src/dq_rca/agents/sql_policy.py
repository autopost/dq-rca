"""SQL policy for proposed remediation: what a plan may contain, checked by code (ADR-0020).

Two layers. The policy here looks at the statement text and at the plan the warehouse
returns for it; the warehouse (``SqlValidator``, ``EXPLAIN``) checks the statement
against the live schema. Neither executes anything (ADR-0013).

- One statement per action, starting with SELECT, WITH, INSERT, UPDATE or DELETE. DDL
  and other commands belong in a ``config`` or ``escalation`` action, for a human.
- What a statement writes is read from the plan (``Update on raw.orders``), not from its
  first keyword, so a DELETE inside a ``WITH`` is seen.
- A plan that updates or deletes rows must contain a containment action: stop the
  damage spreading before rewriting data.

When the Proposer cannot satisfy the policy within its retries, the failing actions are
turned into escalations instead of being dropped: the SQL and the reasons go to the
owning team.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from dq_rca.domain import ActionKind, RemediationAction, RemediationPhase, RemediationPlan
from dq_rca.ports import SqlValidator

ALLOWED_STATEMENTS = frozenset({"select", "with", "insert", "update", "delete"})
REWRITES = frozenset({"update", "delete"})

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_WRITE_NODE = re.compile(r"^\s*(?:->\s*)?(Insert|Update|Delete|Merge) on ([\w.\"]+)")


def normalize(statement: str) -> str:
    """Strip comments, surrounding whitespace and trailing semicolons."""
    text = _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", statement))
    return text.strip().rstrip(";").strip()


def statement_problems(statement: str) -> list[str]:
    text = normalize(statement)
    if not text:
        return ["the artifact is not a SQL statement"]
    if ";" in text:
        return ["more than one statement (or a semicolon in a literal); use one per action"]
    keyword = text.split(None, 1)[0].lower()
    if keyword not in ALLOWED_STATEMENTS:
        return [
            f"{keyword.upper()} statements are not allowed; put schema changes and other "
            "commands in a `config` or `escalation` action for the owning team"
        ]
    return []


def writes(plan: Sequence[str]) -> list[tuple[str, str]]:
    """``(operation, table)`` for every write node in an ``EXPLAIN (VERBOSE)`` plan."""
    found = []
    for line in plan:
        match = _WRITE_NODE.match(line)
        if match:
            found.append((match.group(1).lower(), match.group(2).replace('"', "")))
    return found


@dataclass
class PlanValidation:
    failing: dict[int, list[str]] = field(default_factory=dict)
    """Problems by action index (0-based)."""
    plan_problems: list[str] = field(default_factory=list)
    checked: dict[int, str] = field(default_factory=dict)
    """What each valid SQL action would do, by action index; for the report."""

    @property
    def ok(self) -> bool:
        return not self.failing and not self.plan_problems

    def problems(self) -> list[str]:
        """All problems, as the Proposer reads them (actions numbered from 1)."""
        return self.plan_problems + [
            f"action {index + 1}: {'; '.join(problems)}"
            for index, problems in sorted(self.failing.items())
        ]


def validate_plan(plan: RemediationPlan, validator: SqlValidator | None) -> PlanValidation:
    result = PlanValidation()
    rewrites: list[int] = []
    for index, action in enumerate(plan.actions):
        if action.kind not in (ActionKind.SQL, ActionKind.BACKFILL):
            continue
        problems = statement_problems(action.artifact)
        if not problems and validator is None:
            problems = ["no SQL validator is configured; the statement cannot be checked"]
        if problems:
            result.failing[index] = problems
            continue
        assert validator is not None
        explained = validator.explain(normalize(action.artifact))
        if not explained.ok:
            result.failing[index] = [f"EXPLAIN failed: {explained.error}"]
            continue
        operations = writes(explained.plan)
        if any(op in REWRITES for op, _ in operations):
            rewrites.append(index)
        result.checked[index] = (
            ", ".join(f"{op} on {table}" for op, table in operations) or "read only"
        )

    if rewrites and not plan.actions_in(RemediationPhase.CONTAINMENT):
        result.plan_problems.append(
            "the plan updates or deletes rows but has no containment action; add one that "
            "stops the damage spreading first (e.g. pause the job or hold the consumers)"
        )
        for index in rewrites:
            result.failing.setdefault(index, []).append("rewrites data without containment")
            result.checked.pop(index, None)
    return result


def downgrade(plan: RemediationPlan, validation: PlanValidation) -> RemediationPlan:
    """Turn failing SQL actions into escalations that carry the SQL and the reasons."""
    actions = [
        _escalation(action, validation.failing[index]) if index in validation.failing else action
        for index, action in enumerate(plan.actions)
    ]
    return plan.model_copy(update={"actions": actions})


def _escalation(action: RemediationAction, problems: list[str]) -> RemediationAction:
    reasons = "; ".join(problems)
    return action.model_copy(
        update={
            "kind": ActionKind.ESCALATION,
            "title": f"Manual review: {action.title}",
            "artifact": f"-- Not validated by DQ-RCA: {reasons}\n{action.artifact}",
            "rationale": f"{action.rationale} Escalated because: {reasons}.",
        }
    )
