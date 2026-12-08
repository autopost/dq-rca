from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from dq_rca.domain import BatchRef, ColumnProfile, ColumnSchema, DatasetProfile, schema_fingerprint

ORDERS = [
    ColumnSchema(name="order_id", data_type="text"),
    ColumnSchema(name="amount", data_type="numeric"),
]


def test_fingerprint_ignores_column_order() -> None:
    assert schema_fingerprint(ORDERS) == schema_fingerprint(reversed(ORDERS))


def test_fingerprint_detects_rename_and_type_change() -> None:
    renamed = [ColumnSchema(name="order_ref", data_type="text"), ORDERS[1]]
    retyped = [ORDERS[0], ColumnSchema(name="amount", data_type="text")]
    baseline = schema_fingerprint(ORDERS)

    assert schema_fingerprint(renamed) != baseline
    assert schema_fingerprint(retyped) != baseline


def test_profile_rejects_stats_for_unknown_column() -> None:
    with pytest.raises(ValidationError, match="not in schema"):
        DatasetProfile(
            dataset="raw.orders",
            batch=BatchRef(batch_id="b1"),
            profiled_at=datetime.now(UTC),
            row_count=10,
            columns=ORDERS,
            column_profiles={"customer_id": ColumnProfile(name="customer_id", null_rate=0.0)},
        )


def test_profile_round_trips_through_json() -> None:
    profile = DatasetProfile(
        dataset="raw.orders",
        batch=BatchRef(batch_id="b1"),
        profiled_at=datetime.now(UTC),
        row_count=10,
        columns=ORDERS,
        column_profiles={"amount": ColumnProfile(name="amount", null_rate=0.0, p50=42.0)},
    )
    assert DatasetProfile.model_validate_json(profile.model_dump_json()) == profile
