"""Markdown rendering of an incident report: what happened, why, and on what evidence."""

from dq_rca.domain import Hypothesis, IncidentReport, RemediationPhase, RemediationPlan


def render_markdown(report: IncidentReport) -> str:
    incident = report.incident
    lines = [
        f"# Incident {incident.incident_id}",
        "",
        f"**Status:** {report.status.value} · **Severity:** {incident.severity.value} · "
        f"**Effective tier:** {incident.effective_tier.value} · "
        f"**Integration level:** {incident.integration_level.value}",
        "",
        f"- **Batch:** {incident.batch_id}",
        f"- **Origin:** `{incident.origin_dataset}` ({incident.anomaly_type.value})",
        f"- **Blast radius:** {', '.join(f'`{d}`' for d in incident.blast_radius) or '(unknown)'}",
        f"- **Severity rationale:** {incident.severity_rationale}",
    ]
    if incident.ongoing_batches:
        lines.append(f"- **Persisted in batches:** {', '.join(incident.ongoing_batches)}")
    if incident.possibly_related:
        lines.append(f"- **Possibly related:** {', '.join(incident.possibly_related)}")

    lines += ["", "## Findings", ""]
    lines += [
        f"- `{f.dataset}`{'.' + f.column if f.column else ''} · {f.check.value} "
        f"({f.rule_source.value}, score {f.score:.1f}): {f.detail}"
        for f in incident.findings
    ]

    lines += ["", "## Diagnosis", ""]
    if report.diagnosis is None:
        lines.append("No grounded diagnosis. See notes.")
    else:
        for rank, hypothesis in enumerate(report.diagnosis.hypotheses, start=1):
            lines += _hypothesis(rank, hypothesis)
        if report.diagnosis.open_questions:
            lines += ["", "**Open questions:**", ""]
            lines += [f"- {q}" for q in report.diagnosis.open_questions]

    if report.pending_request is not None:
        request = report.pending_request
        lines += ["", f"## Waiting for a human ({request.kind.value})", "", request.question]

    if report.plan is not None:
        lines += _plan(report.plan, report.plan_approved)

    if report.notes:
        lines += ["", "## Notes", ""]
        lines += [f"- {note}" for note in report.notes]

    lines += ["", "## Evidence", ""]
    lines += [f"- `{e.evidence_id}`: {e.summary}" for e in report.evidence]
    return "\n".join(lines) + "\n"


def _hypothesis(rank: int, hypothesis: Hypothesis) -> list[str]:
    lines = [
        f"{rank}. **{hypothesis.cause.value}** (confidence {hypothesis.confidence:.0%}): "
        f"{hypothesis.statement}",
    ]
    if hypothesis.supporting_evidence:
        cited = ", ".join(f"`{e}`" for e in hypothesis.supporting_evidence)
        lines.append(f"   - Evidence: {cited}")
    for alternative in hypothesis.ruled_out:
        cited = ", ".join(f"`{e}`" for e in alternative.evidence)
        lines.append(
            f"   - Ruled out: {alternative.alternative}: {alternative.reason}"
            + (f" ({cited})" if cited else "")
        )
    return lines


APPROVAL = {True: "approved by a human", False: "rejected by a human", None: "not approved"}


def _plan(plan: RemediationPlan, approved: bool | None) -> list[str]:
    lines = [
        "",
        f"## Remediation plan ({APPROVAL[approved]})",
        "",
        plan.summary,
        "",
        "Proposed only: DQ-RCA does not apply changes.",
    ]
    number = 0
    for phase in RemediationPhase:
        actions = plan.actions_in(phase)
        if not actions:
            continue
        lines += ["", f"### {phase.value.capitalize()}", ""]
        for action in actions:
            number += 1
            target = f" on `{action.target_dataset}`" if action.target_dataset else ""
            lines += [
                f"{number}. **{action.title}** ({action.kind.value}{target}; risk "
                f"{action.risk.value}, {'reversible' if action.reversible else 'irreversible'})",
                f"   {action.rationale}",
                "",
                "   ```" + ("sql" if action.kind.value in ("sql", "backfill") else ""),
                *[f"   {line}" for line in action.artifact.splitlines()],
                "   ```",
            ]
    return lines
