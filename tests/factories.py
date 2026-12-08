"""Builders for domain objects used across tests."""

from dq_rca.domain import CheckKind, Finding, RuleSource


def make_finding(dataset: str = "raw.orders", **overrides: object) -> Finding:
    values: dict[str, object] = {
        "finding_id": f"f:{dataset}",
        "dataset": dataset,
        "column": "customer_id",
        "batch_id": "b31",
        "check": CheckKind.NULL_RATE,
        "rule_source": RuleSource.LEARNED,
        "observed": 1.0,
        "expected": "<= 0.01",
        "score": 42.0,
        "detail": "null rate jumped from 0.001 to 1.0",
    }
    values.update(overrides)
    return Finding.model_validate(values)
