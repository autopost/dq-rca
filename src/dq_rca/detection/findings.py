"""Helpers shared by declared and learned checks."""

from dq_rca.domain import CheckKind, RuleSource


def finding_id(
    dataset: str,
    batch_id: str,
    check: CheckKind,
    column: str | None,
    rule: RuleSource,
    suffix: str = "",
) -> str:
    """Deterministic id: re-profiling a batch yields the same ids for the same findings."""
    parts = [dataset, batch_id, check.value, column or "_", rule.value]
    if suffix:
        parts.append(suffix)
    return "/".join(parts)
