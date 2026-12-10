"""Remediation-Proposer: prompt, structured output and brief (ADR-0013, ADR-0020).

Runs after a grounded diagnosis. It has no investigation tools: it works from the
diagnosis, the evidence the diagnosis cites, and the current schemas of the datasets it
may touch. It finishes by calling ``submit_plan``; the plan is then checked by code
(``sql_policy``) and by the warehouse (``EXPLAIN``), and a failed check goes back to it
as a critique. DQ-RCA never applies the plan.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from dq_rca.agents.diagnoser import decode_json_fields, inline_schema
from dq_rca.domain import (
    ActionKind,
    Catalog,
    ColumnSchema,
    Diagnosis,
    Evidence,
    Incident,
    RemediationAction,
    RemediationPhase,
    RemediationPlan,
)

SUBMIT_PLAN = "submit_plan"

PHASE_DEFINITIONS: dict[RemediationPhase, str] = {
    RemediationPhase.CONTAINMENT: "stop the damage spreading: pause a job, hold or flag "
    "consumers, quarantine affected batches",
    RemediationPhase.CORRECTION: "fix the cause and the affected data",
    RemediationPhase.PREVENTION: "make a recurrence impossible or detected earlier",
}

KIND_DEFINITIONS: dict[ActionKind, str] = {
    ActionKind.SQL: "one PostgreSQL statement run in the warehouse",
    ActionKind.BACKFILL: "one PostgreSQL statement that recomputes affected batches",
    ActionKind.CONFIG: "a change to job code, loader mapping, schedule or schema, "
    "described precisely (YAML, a diff or instructions)",
    ActionKind.CHECK: "a new or tightened data-quality check or contract, as catalog YAML",
    ActionKind.ALERT: "a new alert or notification route",
    ActionKind.ESCALATION: "a hand-over to the owning team, with what they must do",
}

PROPOSER_PROMPT = """\
You are the remediation planner of a data-quality monitoring system. An incident has \
been diagnosed; propose how to fix it. Humans review and apply your plan: nothing you \
propose is executed automatically.

Phases:
{phases}

Action kinds:
{kinds}

Rules:
- Address the diagnosed cause, not only the symptom, and fix the data of every \
affected batch listed in the brief.
- `sql` and `backfill` artifacts are a single PostgreSQL statement: SELECT, INSERT, \
UPDATE or DELETE (WITH allowed), no semicolons. Use only tables and columns from the \
schemas in the brief, qualified with their schema, and filter by batch so that only \
affected rows are touched. Every statement is checked with EXPLAIN against the \
warehouse before a human sees it.
- No DDL (CREATE, ALTER, DROP, TRUNCATE) and no job code in SQL actions: describe such \
changes in a `config` or `escalation` action.
- A plan that updates or deletes rows must start with a containment action.
- When the fix lies outside the data platform (a producer's release), say what the \
owning team must do in an `escalation` action.
- Keep the plan short: usually 3 to 6 actions. Finish by calling `{submit}` exactly once.
"""


class PlanSubmission(BaseModel):
    """Arguments of ``submit_plan``: a ``RemediationPlan`` without the incident id."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(description="One or two sentences: what the plan does and why.")
    actions: list[RemediationAction] = Field(
        min_length=1, description="In execution order: containment, correction, prevention."
    )


def submit_plan_tool() -> dict[str, Any]:
    return {
        "name": SUBMIT_PLAN,
        "description": "Submit the remediation plan. Call exactly once, when done.",
        "input_schema": inline_schema(PlanSubmission),
    }


def proposer_prompt() -> str:
    def bullets(definitions: Mapping[Any, str]) -> str:
        return "\n".join(f"- `{key.value}`: {text}" for key, text in definitions.items())

    return PROPOSER_PROMPT.format(
        phases=bullets(PHASE_DEFINITIONS), kinds=bullets(KIND_DEFINITIONS), submit=SUBMIT_PLAN
    )


def plan_brief(
    incident: Incident,
    diagnosis: Diagnosis,
    cited: Sequence[Evidence],
    schemas: Mapping[str, Sequence[ColumnSchema]],
    catalog: Catalog,
) -> str:
    batches = [incident.batch_id, *incident.ongoing_batches]
    primary = diagnosis.primary
    lines = [
        f"Incident {incident.incident_id}: {incident.anomaly_type.value} at "
        f"{incident.origin_dataset}, severity {incident.severity.value}.",
        f"Affected batches: {', '.join(batches)}.",
        f"Downstream datasets: {', '.join(incident.blast_radius) or '(unknown without lineage)'}.",
        "",
        f"Diagnosis: {primary.cause.value} (confidence {primary.confidence:.0%}). "
        f"{primary.statement}",
    ]
    lines += [f"Ruled out: {r.alternative}: {r.reason}" for r in primary.ruled_out]
    lines += ["", "Evidence the diagnosis cites:"]
    lines += [f"- {e.summary}" for e in cited]
    lines += ["", "Datasets and their current schemas:"]
    for dataset, columns in schemas.items():
        spec = catalog.spec(dataset)
        lines.append(
            f"- {dataset} ({spec.tier.value}, owner {spec.owner}): "
            + ", ".join(f"{c.name} {c.data_type}" for c in columns)
        )
    return "\n".join(lines)


def parse_plan(incident_id: str, arguments: dict[str, Any]) -> RemediationPlan:
    """Raise ``ValidationError`` when the model's arguments break the contract."""
    submission = PlanSubmission.model_validate(decode_json_fields(arguments))
    return RemediationPlan(
        incident_id=incident_id, summary=submission.summary, actions=submission.actions
    )


PLAN_SHAPE = (
    '{"summary": ..., "actions": [{"phase": ..., "kind": ..., "title": ..., '
    '"target_dataset": ..., "artifact": ..., "rationale": ..., "risk": ..., '
    '"reversible": ...}]}'
)


def plan_critique(problems: Sequence[str], malformed: bool = False) -> str:
    shape = f" Use exactly this shape: {PLAN_SHAPE}." if malformed else ""
    return (
        "Your plan was rejected: "
        + "; ".join(problems)
        + f". Fix these problems and call {SUBMIT_PLAN} again with the whole plan."
        + shape
    )
