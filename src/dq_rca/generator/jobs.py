"""Pipeline job definitions: loaders and in-warehouse SQL transformations (ELT).

Each job declares its inputs and outputs, as an OpenLineage integration does for an
operator; the runner records them per run together with the schema fingerprint it
observes at run time (ADR-0008, ADR-0016). ``offset`` is when the job runs, relative to
the end of the batch window.

Transformations are incremental: each run processes one ``batch_id`` and appends its
rows. Marts are therefore per-batch contributions (``daily_revenue``: one row per date
and country per batch; consumers sum them), not full rebuilds.
"""

from dataclasses import dataclass
from datetime import timedelta

from psycopg import sql

Statement = sql.SQL | sql.Composed
"""A job's SQL, parameterized by ``%(batch_id)s`` and ``%(loaded_at)s``."""

SOURCE_OF: dict[str, str] = {
    "raw.orders": "src.orders_service",
    "raw.payments": "src.payments_api",
}


@dataclass(frozen=True)
class LoadJob:
    """Lands one source feed as-is, evolving the table schema for new fields."""

    name: str
    source: str
    dataset: str
    offset: timedelta


@dataclass(frozen=True)
class TransformJob:
    name: str
    inputs: tuple[str, ...]
    output: str
    offset: timedelta
    statement: Statement


LOAD_JOBS: tuple[LoadJob, ...] = (
    LoadJob("load_orders", SOURCE_OF["raw.orders"], "raw.orders", timedelta(minutes=5)),
    LoadJob("load_payments", SOURCE_OF["raw.payments"], "raw.payments", timedelta(minutes=6)),
)

ORDERS_ENRICHED_COLUMNS: dict[str, str] = {
    "order_id": "o.order_id",
    "customer_id": "o.customer_id",
    "country": "o.country",
    "order_amount": "o.amount",
    "paid_amount": "p.amount",
    "payment_status": "p.status",
    "created_at": "o.created_at",
}


def orders_enriched_statement(nullify: tuple[str, float] | None = None) -> Statement:
    """Build ``build_orders_enriched``.

    ``nullify=(column, rate)`` is the buggy release used by the ``nullify_column`` fault:
    a mapping that silently loses ``column`` for a deterministic ``rate`` of the rows.
    """
    expressions: list[sql.Composable] = []
    for column, expression in ORDERS_ENRICHED_COLUMNS.items():
        value: sql.Composable = sql.SQL(expression)
        if nullify is not None and nullify[0] == column:
            value = sql.SQL(
                "CASE WHEN mod(abs(hashtext(o.order_id)), 1000) < {} THEN NULL ELSE {} END"
            ).format(sql.Literal(round(nullify[1] * 1000)), value)
        expressions.append(value)
    return sql.SQL(
        "INSERT INTO staging.orders_enriched ({columns}, batch_id, loaded_at)\n"
        "SELECT {expressions}, o.batch_id, %(loaded_at)s\n"
        "FROM raw.orders o\n"
        "LEFT JOIN raw.payments p ON p.order_id = o.order_id AND p.batch_id = o.batch_id\n"
        "WHERE o.batch_id = %(batch_id)s"
    ).format(
        columns=sql.SQL(", ").join(map(sql.Identifier, ORDERS_ENRICHED_COLUMNS)),
        expressions=sql.SQL(", ").join(expressions),
    )


_DAILY_REVENUE = sql.SQL("""
INSERT INTO mart.daily_revenue
    (revenue_date, country, gross_revenue, order_count, batch_id, loaded_at)
SELECT (created_at AT TIME ZONE 'UTC')::date,
       coalesce(country, 'UNKNOWN'),
       coalesce(sum(paid_amount) FILTER (WHERE payment_status = 'captured'), 0),
       count(*),
       batch_id,
       %(loaded_at)s
FROM staging.orders_enriched
WHERE batch_id = %(batch_id)s
GROUP BY 1, 2, batch_id
""")

# Segments for the customers seen in this batch, from their full history so far.
_CUSTOMER_SEGMENTS = sql.SQL("""
INSERT INTO mart.customer_segments
    (customer_id, segment, lifetime_value, order_count, batch_id, loaded_at)
SELECT h.customer_id,
       CASE WHEN h.ltv >= 1000 THEN 'vip'
            WHEN h.orders >= 3 THEN 'loyal'
            ELSE 'new' END,
       h.ltv,
       h.orders,
       %(batch_id)s,
       %(loaded_at)s
FROM (
    SELECT s.customer_id,
           coalesce(sum(s.paid_amount) FILTER (WHERE s.payment_status = 'captured'), 0) AS ltv,
           count(*) AS orders
    FROM staging.orders_enriched s
    WHERE s.customer_id IN (SELECT customer_id FROM staging.orders_enriched
                            WHERE batch_id = %(batch_id)s)
      AND s.loaded_at <= %(loaded_at)s
    GROUP BY s.customer_id
) h
""")

TRANSFORM_JOBS: tuple[TransformJob, ...] = (
    TransformJob(
        "build_orders_enriched",
        ("raw.orders", "raw.payments"),
        "staging.orders_enriched",
        timedelta(minutes=15),
        orders_enriched_statement(),
    ),
    TransformJob(
        "build_daily_revenue",
        ("staging.orders_enriched",),
        "mart.daily_revenue",
        timedelta(minutes=20),
        _DAILY_REVENUE,
    ),
    TransformJob(
        "build_customer_segments",
        ("staging.orders_enriched",),
        "mart.customer_segments",
        timedelta(minutes=22),
        _CUSTOMER_SEGMENTS,
    ),
)

JOB_PRODUCING: dict[str, str] = {
    **{job.dataset: job.name for job in LOAD_JOBS},
    **{job.output: job.name for job in TRANSFORM_JOBS},
}
