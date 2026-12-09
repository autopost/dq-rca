"""Root-Cause-Diagnoser: prompt, structured output and grounding check (ADR-0003).

The model investigates with read-only tools and finishes by calling
``submit_diagnosis``, whose arguments are validated against domain contracts. Code,
not the model, then checks that every cited evidence id exists. A failed check goes
back to the model as a critique; the graph bounds the retries.
"""

from collections.abc import Collection, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dq_rca.domain import Diagnosis, Evidence, Hypothesis, Incident, RootCause

SUBMIT_DIAGNOSIS = "submit_diagnosis"

CAUSE_DEFINITIONS: dict[RootCause, str] = {
    RootCause.UPSTREAM_SCHEMA_CHANGE: "a producer changed its schema (rename, drop, type)",
    RootCause.UPSTREAM_OUTAGE: "a producer, or part of it, stopped delivering data",
    RootCause.UPSTREAM_DELAY: "data arrives, but late",
    RootCause.SEMANTIC_CHANGE: "same schema, different meaning (units, encoding, codes)",
    RootCause.TRANSFORMATION_BUG: "a defect in a pipeline job, typically after its deploy",
    RootCause.DUPLICATE_LOAD: "the same data was loaded more than once",
    RootCause.UNKNOWN: "the evidence does not support any cause",
}

SYSTEM_PROMPT = """\
You are the root-cause analyst of a data-quality monitoring system. Deterministic \
checks have already detected an incident and located its most upstream symptom (the \
origin). Your job is to explain why it happened.

Root causes:
{causes}

Rules:
- Use only the evidence you are given or retrieve with tools. Every evidence item has \
an id such as `finding:...`, `run:...` or `change:...`. Cite ids exactly as written.
- A symptom is not a cause. Ask what changed, and where, before the symptom appeared.
- Rule out the strongest alternative explanations, citing the evidence that rules them \
out. Changes marked as not in the lineage of the origin, or downstream of it, rarely \
explain it.
- Confidence is your probability that the cause is right. Use below 0.6 when the \
evidence is indirect, and list what you would need to know in `open_questions`.
- Investigate with tools only when the given evidence is not enough. Your tool budget \
is {budget} calls. Finish by calling `{submit}` exactly once.
"""


class DiagnosisSubmission(BaseModel):
    """Arguments of ``submit_diagnosis``: a ``Diagnosis`` without the incident id."""

    model_config = ConfigDict(extra="forbid")

    hypotheses: list[Hypothesis] = Field(
        min_length=1, description="Most likely first. Usually one primary and 0-2 alternatives."
    )
    open_questions: list[str] = Field(
        default_factory=list, description="What a human could answer to raise confidence."
    )


def submit_tool() -> dict[str, Any]:
    return {
        "name": SUBMIT_DIAGNOSIS,
        "description": "Submit the final diagnosis. Call exactly once, when done.",
        "input_schema": DiagnosisSubmission.model_json_schema(),
    }


def system_prompt(tool_budget: int) -> str:
    causes = "\n".join(f"- `{c.value}`: {d}" for c, d in CAUSE_DEFINITIONS.items())
    return SYSTEM_PROMPT.format(causes=causes, budget=tool_budget, submit=SUBMIT_DIAGNOSIS)


def incident_brief(incident: Incident, evidence: Sequence[Evidence]) -> str:
    level = incident.integration_level
    lines = [
        f"Incident {incident.incident_id}, batch {incident.batch_id}.",
        f"Origin (most upstream symptom): {incident.origin_dataset}; "
        f"anomaly type: {incident.anomaly_type.value}; severity {incident.severity.value}.",
        f"Integration level {level.value}: "
        + (
            "lineage and run events available"
            if level.has_lineage
            else "no lineage and no run events; reason from profiles and the catalog"
        )
        + (", change events available." if level.has_change_events else ", no change events."),
        "",
        "Evidence:",
    ]
    lines += [f"- `{e.evidence_id}`: {e.summary}" for e in evidence]
    return "\n".join(lines)


def parse_submission(incident_id: str, arguments: dict[str, Any]) -> Diagnosis:
    """Raise ``ValidationError`` when the model's arguments break the contract."""
    submission = DiagnosisSubmission.model_validate(arguments)
    return Diagnosis(
        incident_id=incident_id,
        hypotheses=submission.hypotheses,
        open_questions=submission.open_questions,
    )


def grounding_problems(diagnosis: Diagnosis, evidence_ids: Collection[str]) -> list[str]:
    """Deterministic grounding check: every cited id must exist."""
    unknown = sorted(diagnosis.cited_evidence() - set(evidence_ids))
    return [f"cited evidence that does not exist: {', '.join(unknown)}"] if unknown else []


def critique(problems: Sequence[str]) -> str:
    return (
        "Your diagnosis was rejected: "
        + "; ".join(problems)
        + ". Cite only evidence ids from the incident brief or from tool results, "
        f"then call {SUBMIT_DIAGNOSIS} again."
    )


def validation_problems(error: ValidationError) -> list[str]:
    return [f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors()]
