"""Builders for domain objects used across tests."""

from datetime import UTC, datetime, timedelta

from dq_rca.domain import (
    BatchRef,
    CheckKind,
    ColumnProfile,
    ColumnSchema,
    DatasetProfile,
    Finding,
    RuleSource,
)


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


ORDERS_COLUMNS = [
    ColumnSchema(name="order_id", data_type="text"),
    ColumnSchema(name="customer_id", data_type="text"),
    ColumnSchema(name="country", data_type="text"),
    ColumnSchema(name="amount", data_type="numeric"),
    ColumnSchema(name="items", data_type="integer"),
]


def make_profile(
    dataset: str = "raw.orders",
    batch: int = 0,
    *,
    row_count: int = 600,
    customer_null_rate: float = 0.0,
    amount_p50: float = 60.0,
    items_p50: float = 2.0,
    countries: dict[str, float] | None = None,
    columns: list[ColumnSchema] | None = None,
    freshness_lag: timedelta | None = timedelta(minutes=1),
    distinct_order_ids: int | None = None,
) -> DatasetProfile:
    """A raw.orders-like profile; ``batch`` also orders profiles in time."""
    start = datetime(2026, 3, 2, tzinfo=UTC) + timedelta(hours=batch)
    columns = columns if columns is not None else ORDERS_COLUMNS
    names = {column.name for column in columns}
    return DatasetProfile(
        dataset=dataset,
        batch=BatchRef(batch_id=f"b{batch:04d}"),
        profiled_at=start + timedelta(hours=1),
        row_count=row_count,
        latest_record_at=start + timedelta(minutes=65),
        freshness_lag=freshness_lag,
        columns=columns,
        column_profiles={
            name: stats
            for name, stats in _column_profiles(
                row_count, customer_null_rate, amount_p50, items_p50, countries, distinct_order_ids
            ).items()
            if name in names
        },
    )


def _column_profiles(
    row_count: int,
    customer_null_rate: float,
    amount_p50: float,
    items_p50: float,
    countries: dict[str, float] | None,
    distinct_order_ids: int | None,
) -> dict[str, ColumnProfile]:
    return {
        "order_id": ColumnProfile(
            name="order_id",
            null_rate=0.0,
            distinct_count=distinct_order_ids if distinct_order_ids is not None else row_count,
        ),
        "customer_id": ColumnProfile(name="customer_id", null_rate=customer_null_rate),
        "country": ColumnProfile(
            name="country",
            null_rate=0.0,
            top_values=countries or {"US": 0.3, "DE": 0.3, "PL": 0.2, "UA": 0.2},
        ),
        "amount": ColumnProfile(
            name="amount",
            null_rate=0.0,
            min=1.0,
            max=500.0,
            mean=amount_p50 * 1.1,
            p50=amount_p50,
            p95=amount_p50 * 3,
        ),
        "items": ColumnProfile(
            name="items", null_rate=0.0, mean=items_p50, p50=items_p50, p95=items_p50 + 2
        ),
    }


def history(n: int = 20, **overrides: object) -> list[DatasetProfile]:
    """``n`` slightly noisy baseline profiles, newest first, for batches 0..n-1."""
    noise = [0, 3, -2, 5, -4, 1, -1, 4, -3, 2] * (n // 10 + 1)
    profiles = [
        make_profile(
            batch=i,
            row_count=600 + noise[i] * 4,
            customer_null_rate=0.0,
            amount_p50=60.0 + noise[i] * 0.3,
            **overrides,  # type: ignore[arg-type]
        )
        for i in range(n)
    ]
    return list(reversed(profiles))
