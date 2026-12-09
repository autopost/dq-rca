from datetime import timedelta

from dq_rca.detection import declared_findings
from dq_rca.domain import CheckKind, ColumnSchema, DatasetSpec, Finding, RuleSource, Tier
from tests.factories import ORDERS_COLUMNS, make_profile

SPEC = DatasetSpec.model_validate(
    {
        "owner": "team",
        "tier": "tier-3",
        "contract": {
            "freshness_sla": "2h",
            "columns": {
                "order_id": {"type": "text", "nullable": False, "unique": True},
                "customer_id": {"type": "text", "nullable": False},
                "amount": {"type": "numeric", "min": 0, "max": 1000},
            },
        },
    }
)


def checks(findings: list[Finding]) -> set[tuple[CheckKind, str | None]]:
    return {(f.check, f.column) for f in findings}


def test_clean_profile_has_no_findings() -> None:
    assert declared_findings(make_profile(), SPEC) == []


def test_without_contract_nothing_is_declared() -> None:
    spec = DatasetSpec(owner="team", tier=Tier.TIER_3)
    assert declared_findings(make_profile(customer_null_rate=1.0), spec) == []


def test_null_in_non_nullable_column() -> None:
    findings = declared_findings(make_profile(customer_null_rate=0.2), SPEC)
    assert checks(findings) == {(CheckKind.NULL_RATE, "customer_id")}
    assert findings[0].rule_source is RuleSource.DECLARED
    assert 1 <= findings[0].score <= 10


def test_duplicates_in_unique_column() -> None:
    findings = declared_findings(make_profile(row_count=1200, distinct_order_ids=600), SPEC)
    assert (CheckKind.UNIQUENESS, "order_id") in checks(findings)
    assert next(f for f in findings if f.check is CheckKind.UNIQUENESS).observed == 600


def test_value_above_declared_maximum() -> None:
    profile = make_profile()
    amount = profile.column_profiles["amount"].model_copy(update={"max": 5000.0})
    profile = profile.model_copy(
        update={"column_profiles": {**profile.column_profiles, "amount": amount}}
    )

    findings = declared_findings(profile, SPEC)
    assert checks(findings) == {(CheckKind.RANGE, "amount")}
    assert findings[0].score == 10  # 5x the limit: capped


def test_freshness_sla() -> None:
    late = make_profile(freshness_lag=timedelta(hours=3))
    assert checks(declared_findings(late, SPEC)) == {(CheckKind.FRESHNESS, None)}


def test_missing_and_retyped_columns() -> None:
    columns = [c for c in ORDERS_COLUMNS if c.name != "customer_id"]
    columns = [
        ColumnSchema(name="amount", data_type="text") if c.name == "amount" else c for c in columns
    ]
    profile = make_profile(columns=columns)
    assert {(CheckKind.SCHEMA_DRIFT, "customer_id"), (CheckKind.SCHEMA_DRIFT, "amount")} <= checks(
        declared_findings(profile, SPEC)
    )
