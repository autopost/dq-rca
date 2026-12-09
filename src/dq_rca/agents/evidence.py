"""Evidence builders: turn observed facts into ``Evidence`` with stable ids (ADR-0003).

Summaries are what the LLM reads; payloads are what the report shows. Comparisons that
code can do reliably (schema diffs, version changes, where a change sits in the lineage)
are computed here and stated as facts, so the model reasons over them instead of
re-deriving them.
"""

from collections.abc import Sequence

from dq_rca.domain import (
    ChangeEvent,
    ColumnSchema,
    DatasetIO,
    DatasetProfile,
    DatasetSpec,
    Evidence,
    EvidenceSource,
    Finding,
    HumanRequest,
    HumanResponse,
    LineageGraph,
    PipelineRun,
)


def finding_evidence(finding: Finding) -> Evidence:
    return Evidence(
        evidence_id=f"finding:{finding.finding_id}",
        source=EvidenceSource.FINDING,
        summary=f"{finding.dataset}: {finding.detail} [{finding.rule_source.value} check]",
        payload={
            "dataset": finding.dataset,
            "column": finding.column,
            "check": finding.check.value,
            "rule_source": finding.rule_source.value,
            "observed": finding.observed,
            "score": round(finding.score, 1),
        },
    )


def catalog_evidence(dataset: str, spec: DatasetSpec, declared: bool) -> Evidence:
    parts = [f"{dataset}: {spec.tier.value}, owner {spec.owner}"]
    if spec.description:
        parts.append(spec.description)
    if spec.pii:
        parts.append("contains PII (row sampling disabled)")
    if not declared:
        parts.append("not declared in the catalog (defaults apply)")
    return Evidence(
        evidence_id=f"catalog:{dataset}",
        source=EvidenceSource.CATALOG,
        summary="; ".join(parts),
        payload={"tier": spec.tier.value, "owner": spec.owner, "pii": spec.pii},
    )


def lineage_evidence(origin: str, lineage: LineageGraph) -> Evidence:
    upstream = sorted(lineage.upstream(origin))
    downstream = sorted(lineage.downstream(origin))
    return Evidence(
        evidence_id=f"lineage:{origin}",
        source=EvidenceSource.LINEAGE,
        summary=(
            f"{origin} is fed by: {', '.join(upstream) or 'nothing (a source)'}; "
            f"it feeds: {', '.join(downstream) or 'nothing'}"
        ),
        payload={"upstream": list(upstream), "downstream": list(downstream)},
    )


def run_evidence(run: PipelineRun, previous: PipelineRun | None) -> Evidence:
    facts = [
        f"job {run.job_name} v{run.job_version or '?'} processed batch {run.batch_id} "
        f"at {run.started_at:%Y-%m-%d %H:%M} ({run.status.value})"
    ]
    if previous is not None:
        if previous.job_version != run.job_version:
            facts.append(
                f"job version changed from v{previous.job_version} "
                f"(batch {previous.batch_id}) to v{run.job_version}"
            )
        for label, now, before in (
            ("input", run.inputs, previous.inputs),
            ("output", run.outputs, previous.outputs),
        ):
            facts += _schema_changes(label, now, before, previous.batch_id)
    return Evidence(
        evidence_id=f"run:{run.run_id}",
        source=EvidenceSource.RUN,
        summary="; ".join(facts),
        payload={
            "job": run.job_name,
            "version": run.job_version,
            "batch_id": run.batch_id,
            "started_at": run.started_at.isoformat(),
            "inputs": [io.dataset for io in run.inputs],
            "outputs": [io.dataset for io in run.outputs],
        },
    )


def change_evidence(change: ChangeEvent, relation: str) -> Evidence:
    version = f" to {change.version}" if change.version else ""
    return Evidence(
        evidence_id=f"change:{change.change_id}",
        source=EvidenceSource.CHANGE_LOG,
        summary=(
            f"{change.kind.value} of {change.target}{version} at "
            f"{change.occurred_at:%Y-%m-%d %H:%M} by {change.author or 'unknown'}: "
            f"{change.description} [{relation}]"
        ),
        payload={
            "kind": change.kind.value,
            "target": change.target,
            "version": change.version,
            "occurred_at": change.occurred_at.isoformat(),
            "relation": relation,
        },
    )


def profile_history_evidence(
    dataset: str, column: str | None, profiles: Sequence[DatasetProfile]
) -> Evidence:
    """Recent values of the key metrics of one dataset or column, oldest first."""
    rows = []
    for profile in reversed(profiles):
        row: dict[str, float | int | str | None] = {
            "batch": profile.batch.batch_id,
            "rows": profile.row_count,
        }
        stats = profile.column_profiles.get(column) if column else None
        if stats is not None:
            row["null_rate"] = round(stats.null_rate, 4)
            if stats.p50 is not None:
                row["p50"] = round(stats.p50, 2)
            if stats.top_values:
                top = sorted(stats.top_values.items(), key=lambda kv: -kv[1])[:3]
                row["top"] = ", ".join(f"{k} {v:.0%}" for k, v in top)
        if profile.freshness_lag is not None:
            row["lag_min"] = round(profile.freshness_lag.total_seconds() / 60)
        rows.append(row)
    subject = f"{dataset}.{column}" if column else dataset
    lines = [" ".join(f"{k}={v}" for k, v in row.items()) for row in rows]
    return Evidence(
        evidence_id=f"profile_history:{dataset}:{column or 'rows'}",
        source=EvidenceSource.PROFILE_HISTORY,
        summary=f"history of {subject}, oldest first: " + " | ".join(lines),
        payload={"rows": rows},
    )


def human_evidence(number: int, request: HumanRequest, response: HumanResponse) -> Evidence:
    return Evidence(
        evidence_id=f"human:{number}",
        source=EvidenceSource.HUMAN,
        summary=f"Asked: {request.question} Answered: {response.answer or '(no answer)'}",
        payload={"question": request.question, "answer": response.answer},
    )


def schema_diff(before: Sequence[ColumnSchema], after: Sequence[ColumnSchema]) -> list[str]:
    old = {c.name: c.data_type for c in before}
    new = {c.name: c.data_type for c in after}
    changes = [f"added {name}" for name in sorted(new.keys() - old.keys())]
    changes += [f"removed {name}" for name in sorted(old.keys() - new.keys())]
    changes += [
        f"{name} {old[name]} -> {new[name]}"
        for name in sorted(old.keys() & new.keys())
        if old[name] != new[name]
    ]
    return changes


def _schema_changes(
    label: str, now: Sequence[DatasetIO], before: Sequence[DatasetIO], previous_batch: str | None
) -> list[str]:
    previous = {io.dataset: io for io in before}
    facts = []
    for io in now:
        old = previous.get(io.dataset)
        if old is None or io.columns is None or old.columns is None:
            continue
        changes = schema_diff(old.columns, io.columns)
        if changes:
            facts.append(
                f"{label} {io.dataset} schema changed since batch {previous_batch}: "
                + ", ".join(changes)
            )
    return facts
