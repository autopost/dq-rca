-- =============================================================================
-- Simulated data pipeline (the OBSERVED system).
--
-- Owned and written by the synthetic generator and the native pipeline runner.
-- DQ-RCA reads these tables only through aggregate profiling queries.
-- Every table carries batch_id and loaded_at: batch_id enables run-based batches
-- (L1+), loaded_at enables time-window batches (L0). See docs/integration.md.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS mart;

-- Landed as-is from orders_service.
CREATE TABLE raw.orders (
    order_id     text        NOT NULL,
    customer_id  text,
    country      text,
    amount       numeric(12, 2),
    currency     text,
    created_at   timestamptz NOT NULL,
    batch_id     text        NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON raw.orders (batch_id);

-- Landed as-is from payments_api.
CREATE TABLE raw.payments (
    payment_id   text        NOT NULL,
    order_id     text        NOT NULL,
    amount       numeric(12, 2),
    method       text,
    status       text,
    paid_at      timestamptz,
    batch_id     text        NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON raw.payments (batch_id);

-- Orders joined with their payments.
CREATE TABLE staging.orders_enriched (
    order_id        text        NOT NULL,
    customer_id     text,
    country         text,
    order_amount    numeric(12, 2),
    paid_amount     numeric(12, 2),
    payment_status  text,
    created_at      timestamptz NOT NULL,
    batch_id        text        NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON staging.orders_enriched (batch_id);

-- Tier-1: feeds financial reporting.
CREATE TABLE mart.daily_revenue (
    revenue_date   date        NOT NULL,
    country        text        NOT NULL,
    gross_revenue  numeric(14, 2),
    order_count    integer,
    batch_id       text        NOT NULL,
    loaded_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON mart.daily_revenue (batch_id);

-- Tier-2: feeds marketing analytics.
CREATE TABLE mart.customer_segments (
    customer_id     text        NOT NULL,
    segment         text,
    lifetime_value  numeric(14, 2),
    order_count     integer,
    batch_id        text        NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON mart.customer_segments (batch_id);
