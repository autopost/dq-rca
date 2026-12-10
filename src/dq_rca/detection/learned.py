"""Learned checks: is the batch unusual compared with the dataset's own recent history?

Each metric is compared with a robust baseline (median and floored MAD) over the
previous profiles; the robust z-score is the finding's score (ADR-0018). Learned checks
start after ``min_history`` profiles. Schema drift needs only the previous profile.
"""

from collections.abc import Callable, Sequence
from datetime import timedelta

from dq_rca.detection.config import DetectionConfig
from dq_rca.detection.findings import finding_id
from dq_rca.detection.stats import RobustBaseline, median_shares, robust_baseline, total_variation
from dq_rca.domain import (
    Band,
    CheckKind,
    ColumnProfile,
    DatasetProfile,
    Finding,
    RuleSource,
)

ColumnStat = Callable[[ColumnProfile], float | None]

INTEGER_TYPES = frozenset({"smallint", "integer", "bigint"})

NUMERIC_STATS: dict[str, ColumnStat] = {
    "mean": lambda c: c.mean,
    "p50": lambda c: c.p50,
    "p95": lambda c: c.p95,
}


def learned_findings(
    profile: DatasetProfile, baseline: Sequence[DatasetProfile], config: DetectionConfig
) -> list[Finding]:
    """``baseline``: previous profiles of the same dataset, newest first."""
    findings: list[Finding] = []
    if baseline:
        findings.extend(_schema_drift(profile, baseline[0], config))
    if len(baseline) < config.min_history:
        return findings

    findings.extend(
        _metric(
            profile,
            CheckKind.VOLUME,
            None,
            "row_count",
            float(profile.row_count),
            [float(p.row_count) for p in baseline],
            config,
            relative_floor=config.volume_relative_floor,
        )
    )
    if profile.freshness_lag is not None:
        lags = [p.freshness_lag.total_seconds() for p in baseline if p.freshness_lag is not None]
        findings.extend(
            _metric(
                profile,
                CheckKind.FRESHNESS,
                None,
                "lag_seconds",
                profile.freshness_lag.total_seconds(),
                lags,
                config,
                absolute_floor=config.lag_floor.total_seconds(),
            )
        )

    integer_columns = {c.name for c in profile.columns if c.data_type in INTEGER_TYPES}
    small = profile.row_count < config.min_rows_for_column_stats
    for name, current in profile.column_profiles.items():
        history = [p.column_profiles[name] for p in baseline if name in p.column_profiles]
        if not small:
            findings.extend(
                _metric(
                    profile,
                    CheckKind.NULL_RATE,
                    name,
                    "null_rate",
                    current.null_rate,
                    [c.null_rate for c in history],
                    config,
                    absolute_floor=config.null_rate_floor,
                )
            )
            findings.extend(_distribution(profile, name, current, history, config))
        # An integer statistic moves in whole units; one unit is the smallest scale.
        resolution = 1.0 if name in integer_columns else 0.0
        for stat in ["mean"] if small else list(NUMERIC_STATS):
            read = NUMERIC_STATS[stat]
            value = read(current)
            if value is None:
                continue
            values = [v for v in map(read, history) if v is not None]
            findings.extend(
                _metric(
                    profile,
                    CheckKind.OUTLIER,
                    name,
                    stat,
                    value,
                    values,
                    config,
                    absolute_floor=resolution,
                    relative_floor=config.stat_relative_floors[stat],
                )
            )
    return findings


def missing_output_finding(
    dataset: str,
    batch_id: str,
    waited: timedelta,
    baseline: Sequence[DatasetProfile],
    config: DetectionConfig,
) -> Finding | None:
    """A dataset that has delivered every recent batch has not delivered this one.

    ``waited`` is a lower bound on the arrival lag, so the check is one-sided.
    """
    lags = [p.freshness_lag.total_seconds() for p in baseline if p.freshness_lag is not None]
    if len(lags) < config.min_history:
        return None
    reference = robust_baseline(lags, absolute_floor=config.lag_floor.total_seconds())
    z = reference.z(waited.total_seconds())
    if z < config.z_threshold:
        return None
    return Finding(
        finding_id=finding_id(
            dataset, batch_id, CheckKind.FRESHNESS, None, RuleSource.LEARNED, "missing"
        ),
        dataset=dataset,
        batch_id=batch_id,
        check=CheckKind.FRESHNESS,
        rule_source=RuleSource.LEARNED,
        observed=waited.total_seconds(),
        expected=Band(upper=reference.band(config.z_threshold)[1]),
        score=z,
        detail=(
            f"no output after {waited.total_seconds() / 60:.0f} min; usually arrives "
            f"{reference.median / 60:.0f} min after the batch starts"
        ),
    )


def _metric(
    profile: DatasetProfile,
    check: CheckKind,
    column: str | None,
    stat: str,
    value: float,
    history: Sequence[float],
    config: DetectionConfig,
    absolute_floor: float = 0.0,
    relative_floor: float = 0.0,
) -> list[Finding]:
    if len(history) < config.min_history:
        return []
    reference = robust_baseline(history, absolute_floor, relative_floor)
    z = reference.z(value)
    if abs(z) < config.z_threshold:
        return []
    lower, upper = reference.band(config.z_threshold)
    return [
        Finding(
            finding_id=finding_id(
                profile.dataset, profile.batch.batch_id, check, column, RuleSource.LEARNED, stat
            ),
            dataset=profile.dataset,
            column=column,
            batch_id=profile.batch.batch_id,
            check=check,
            rule_source=RuleSource.LEARNED,
            observed=value,
            expected=Band(lower=lower, upper=upper),
            score=abs(z),
            detail=_describe(stat, column, value, reference, z),
        )
    ]


def _distribution(
    profile: DatasetProfile,
    name: str,
    current: ColumnProfile,
    history: Sequence[ColumnProfile],
    config: DetectionConfig,
) -> list[Finding]:
    shares = current.top_values
    if shares is None:
        return []
    past = [c.top_values for c in history if c.top_values is not None]
    if len(past) < config.min_history:
        return []
    reference = median_shares(past)
    distances = [total_variation(shares, reference) for shares in past]
    baseline = robust_baseline(distances, absolute_floor=config.distribution_floor)
    distance = total_variation(shares, reference)
    z = baseline.z(distance)
    if z < config.z_threshold:
        return []
    shifts = sorted(
        reference.keys() | shares.keys(),
        key=lambda key: -abs(shares.get(key, 0.0) - reference.get(key, 0.0)),
    )[:3]
    changes = ", ".join(
        f"{key} {reference.get(key, 0.0):.0%}->{shares.get(key, 0.0):.0%}" for key in shifts
    )
    return [
        Finding(
            finding_id=finding_id(
                profile.dataset,
                profile.batch.batch_id,
                CheckKind.DISTRIBUTION,
                name,
                RuleSource.LEARNED,
            ),
            dataset=profile.dataset,
            column=name,
            batch_id=profile.batch.batch_id,
            check=CheckKind.DISTRIBUTION,
            rule_source=RuleSource.LEARNED,
            observed=distance,
            expected=Band(upper=baseline.band(config.z_threshold)[1]),
            score=z,
            detail=f"value mix of {name!r} shifted (total variation {distance:.2f}): {changes}",
        )
    ]


def _schema_drift(
    profile: DatasetProfile, previous: DatasetProfile, config: DetectionConfig
) -> list[Finding]:
    if profile.schema_hash == previous.schema_hash:
        return []
    before = {c.name: c.data_type for c in previous.columns}
    after = {c.name: c.data_type for c in profile.columns}
    changes = [f"added {name}" for name in after.keys() - before.keys()]
    changes += [f"removed {name}" for name in before.keys() - after.keys()]
    changes += [
        f"{name} {before[name]} -> {after[name]}"
        for name in before.keys() & after.keys()
        if before[name] != after[name]
    ]
    return [
        Finding(
            finding_id=finding_id(
                profile.dataset,
                profile.batch.batch_id,
                CheckKind.SCHEMA_DRIFT,
                None,
                RuleSource.LEARNED,
            ),
            dataset=profile.dataset,
            batch_id=profile.batch.batch_id,
            check=CheckKind.SCHEMA_DRIFT,
            rule_source=RuleSource.LEARNED,
            observed=profile.schema_hash,
            expected=previous.schema_hash,
            score=config.schema_drift_score,
            detail=f"schema changed since batch {previous.batch.batch_id}: "
            + ", ".join(sorted(changes)),
        )
    ]


def _describe(
    stat: str, column: str | None, value: float, reference: RobustBaseline, z: float
) -> str:
    subject = f"{stat} of {column!r}" if column else stat
    return f"{subject} is {value:.4g}, baseline median {reference.median:.4g} (z = {z:+.1f})"
