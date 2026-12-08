from datetime import timedelta
from decimal import Decimal

import pytest

from dq_rca.generator.faults import (
    DelayLoad,
    DropRegion,
    NullifyColumn,
    RenameColumn,
    RerunLoad,
    ScaleField,
)

ORDERS = [
    {"order_id": "o1", "customer_id": "c1", "country": "PL", "amount": Decimal("10.00")},
    {"order_id": "o2", "customer_id": "c2", "country": "US", "amount": Decimal("20.00")},
]
OFFSETS = [timedelta(minutes=5)]


def test_rename_column_renames_the_field_for_the_target_only() -> None:
    fault = RenameColumn("raw.orders", {"from": "customer_id", "to": "cust_id"}, at_batch=30)

    renamed = fault.deliver("raw.orders", ORDERS)
    assert "customer_id" not in renamed[0]
    assert renamed[0]["cust_id"] == "c1"
    assert fault.deliver("raw.payments", ORDERS) == ORDERS


def test_scale_field_multiplies_values() -> None:
    fault = ScaleField("raw.orders", {"field": "amount", "factor": 100}, at_batch=30)
    assert [r["amount"] for r in fault.deliver("raw.orders", ORDERS)] == [1000, 2000]


def test_drop_region_removes_its_countries_for_a_limited_time() -> None:
    fault = DropRegion(
        "raw.orders", {"region": "central_eastern_europe", "duration": 2}, at_batch=30
    )

    assert [r["country"] for r in fault.deliver("raw.orders", ORDERS)] == ["US"]
    assert [fault.active(n) for n in (29, 30, 31, 32)] == [False, True, True, False]


def test_persistent_faults_stay_active() -> None:
    fault = RenameColumn("raw.orders", {"from": "a", "to": "b"}, at_batch=30)
    assert fault.active(30)
    assert fault.active(1000)


def test_rerun_load_adds_a_second_run_of_the_target_load() -> None:
    fault = RerunLoad("raw.payments", {}, at_batch=30)

    assert fault.load_offsets("raw.payments", OFFSETS) == [
        timedelta(minutes=5),
        timedelta(minutes=8),
    ]
    assert fault.load_offsets("raw.orders", OFFSETS) == OFFSETS
    assert not fault.active(31)


def test_delay_load_shifts_the_target_load() -> None:
    fault = DelayLoad("raw.orders", {"delay_hours": 3}, at_batch=30)
    assert fault.load_offsets("raw.orders", OFFSETS) == [timedelta(hours=3, minutes=5)]


def test_nullify_column_replaces_only_the_producing_job() -> None:
    fault = NullifyColumn(
        "staging.orders_enriched", {"column": "country", "rate": 0.15}, at_batch=30
    )

    assert fault.statement("build_orders_enriched") is not None
    assert fault.statement("build_daily_revenue") is None
    assert fault.change_timing == "within_window"


@pytest.mark.parametrize(
    ("fault", "target", "params"),
    [
        (RenameColumn, "staging.orders_enriched", {"from": "a", "to": "b"}),
        (DropRegion, "raw.payments", {"region": "dach"}),
        (DropRegion, "raw.orders", {"region": "atlantis"}),
        (NullifyColumn, "staging.orders_enriched", {"column": "nope", "rate": 0.1}),
    ],
)
def test_invalid_targets_and_params_are_rejected(
    fault: type[RenameColumn], target: str, params: dict[str, object]
) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        fault(target, params, at_batch=30)
