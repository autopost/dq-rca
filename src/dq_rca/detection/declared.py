"""Declared checks: does the batch break a promise made in its data contract?

Declared findings are scored 1-10 by how far the profile exceeds the declared limit,
relative to that limit. A declared rule works from the first batch; it needs no history.
"""

from datetime import timedelta

from dq_rca.detection.findings import finding_id
from dq_rca.domain import (
    Band,
    CheckKind,
    ColumnContract,
    DatasetProfile,
    DatasetSpec,
    Finding,
    RuleSource,
)

# Contract type names that differ from information_schema.columns.data_type.
TYPE_ALIASES: dict[str, str] = {
    "timestamptz": "timestamp with time zone",
    "timestamp": "timestamp without time zone",
    "int": "integer",
    "varchar": "character varying",
    "float": "double precision",
}

MAX_SCORE = 10.0


def declared_findings(profile: DatasetProfile, spec: DatasetSpec) -> list[Finding]:
    contract = spec.contract
    if contract is None:
        return []
    findings: list[Finding] = []

    if contract.freshness_sla is not None and profile.freshness_lag is not None:
        lag, sla = profile.freshness_lag, contract.freshness_sla
        if lag > sla:
            findings.append(
                _finding(
                    profile,
                    CheckKind.FRESHNESS,
                    None,
                    observed=lag.total_seconds(),
                    expected=Band(upper=sla.total_seconds()),
                    excess=(lag - sla) / sla,
                    detail=f"arrival lag {_hours(lag)} exceeds the freshness SLA of {_hours(sla)}",
                )
            )

    actual_types = {column.name: column.data_type for column in profile.columns}
    for name, column in contract.columns.items():
        if name not in actual_types:
            findings.append(
                _finding(
                    profile,
                    CheckKind.SCHEMA_DRIFT,
                    name,
                    observed="missing",
                    expected=column.type,
                    excess=1.0,
                    detail=f"declared column {name!r} is missing",
                )
            )
            continue
        expected_type = TYPE_ALIASES.get(column.type, column.type)
        if actual_types[name] != expected_type:
            findings.append(
                _finding(
                    profile,
                    CheckKind.SCHEMA_DRIFT,
                    name,
                    observed=actual_types[name],
                    expected=expected_type,
                    excess=1.0,
                    detail=f"column {name!r} is {actual_types[name]}, declared {expected_type}",
                )
            )
        if profile.row_count > 0 and name in profile.column_profiles:
            findings.extend(_column_findings(profile, name, column))
    return findings


def _column_findings(profile: DatasetProfile, name: str, column: ColumnContract) -> list[Finding]:
    stats = profile.column_profiles[name]
    findings: list[Finding] = []

    allowed_nulls = 0.0 if not column.nullable else column.max_null_rate
    if allowed_nulls is not None and stats.null_rate > allowed_nulls:
        findings.append(
            _finding(
                profile,
                CheckKind.NULL_RATE,
                name,
                observed=stats.null_rate,
                expected=Band(upper=allowed_nulls),
                excess=(stats.null_rate - allowed_nulls) / max(allowed_nulls, 0.01),
                detail=f"null rate {stats.null_rate:.1%}, allowed {allowed_nulls:.1%}",
            )
        )

    if column.unique and stats.distinct_count is not None:
        non_null = round(profile.row_count * (1 - stats.null_rate))
        duplicates = non_null - stats.distinct_count
        if duplicates > 0:
            findings.append(
                _finding(
                    profile,
                    CheckKind.UNIQUENESS,
                    name,
                    observed=float(duplicates),
                    expected=Band(upper=0),
                    excess=duplicates / non_null,
                    detail=f"{duplicates} duplicate values among {non_null}",
                )
            )

    if column.min_value is not None and stats.min is not None and stats.min < column.min_value:
        findings.append(
            _range(profile, name, stats.min, column.min_value, column.max_value, "minimum")
        )
    if column.max_value is not None and stats.max is not None and stats.max > column.max_value:
        findings.append(
            _range(profile, name, stats.max, column.min_value, column.max_value, "maximum")
        )
    return findings


def _range(
    profile: DatasetProfile,
    name: str,
    observed: float,
    lower: float | None,
    upper: float | None,
    which: str,
) -> Finding:
    bound = lower if which == "minimum" and lower is not None else upper
    assert bound is not None
    return _finding(
        profile,
        CheckKind.RANGE,
        name,
        observed=observed,
        expected=Band(lower=lower, upper=upper),
        excess=abs(observed - bound) / max(abs(bound), 1.0),
        detail=f"{which} {observed:g} outside the declared range [{lower}, {upper}]",
        suffix=which,
    )


def _finding(
    profile: DatasetProfile,
    check: CheckKind,
    column: str | None,
    *,
    observed: float | str,
    expected: Band | str,
    excess: float,
    detail: str,
    suffix: str = "",
) -> Finding:
    return Finding(
        finding_id=finding_id(
            profile.dataset, profile.batch.batch_id, check, column, RuleSource.DECLARED, suffix
        ),
        dataset=profile.dataset,
        column=column,
        batch_id=profile.batch.batch_id,
        check=check,
        rule_source=RuleSource.DECLARED,
        observed=observed,
        expected=expected,
        score=min(MAX_SCORE, 1.0 + 9.0 * excess),
        detail=detail,
    )


def _hours(value: timedelta) -> str:
    return f"{value.total_seconds() / 3600:.1f}h"
