# ADR-0001: PostgreSQL as the single store for the demo

**Status:** Accepted · **Date:** 2026-12-08

## Context

The demo needs a warehouse to observe, a metadata store (runs, lineage, changes),
DQ-RCA's own state (profile history, incidents), and durable checkpoints for
human-in-the-loop pauses. It must run locally with no cloud services.

## Decision

Use one PostgreSQL 16 instance (docker-compose), separated by schema:
`raw`/`staging`/`mart` (observed pipeline), `meta` (observed metadata), `dq` (DQ-RCA
state), `sim` (ground truth for evaluation only). LangGraph checkpoints use
`PostgresSaver` in the same instance.

## Alternatives considered

- **TimescaleDB.** Hypertables help with high-volume time series. Profile history here is
  one row per dataset per batch, so Timescale adds an extension dependency and reduces
  portability without a measurable benefit.
- **DuckDB (embedded).** No Docker at all, which is attractive. But it gives up
  `PostgresSaver` (durable HITL across processes) and makes `EXPLAIN` validation of
  proposed SQL less representative of a real warehouse.

## Consequences

- One `make up` starts everything; CI uses a Postgres service container.
- HITL pauses survive process restarts: `dq-rca run` can stop and `dq-rca resume` continue.
- Sharing one instance is a demo simplification. In a real deployment the observed
  warehouse and DQ-RCA's store are separate, and DQ-RCA has read-only access to the
  warehouse (docs/integration.md). The schema split keeps that boundary visible.
