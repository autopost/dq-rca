# ADR-0011: Ports for all external inputs; integration levels L0–L3

**Status:** Accepted · **Date:** 2026-12-08

## Context

DQ-RCA must be adoptable by an existing platform without changing its core, and must
provide value before the platform has invested in lineage or change tracking.

## Decision

- Six ports for the outside world: `WarehouseProfiler`, `RunEventSource`,
  `ChangeEventSource`, `CatalogSource`, `IncidentSink`, `HumanGate`; plus
  `StateStore` for its own state. Ports live in `dq_rca.ports` and are owned by the
  core; implementations live in `dq_rca.adapters`.
- Incremental adoption: **L0** profiles + catalog, **L1** + runs/lineage, **L2** +
  change events, **L3** + chat/ticketing. At L0 DQ-RCA runs in an explicit degraded
  mode and says so in every report.
- **Effective tier** at L1+: the most critical tier across an origin's blast radius.
- Two triggers: run-completed events, and a timer (missing data emits no event, so
  freshness requires a timer).

## Alternatives considered

- **Require full integration up front.** A high adoption barrier, and no gradual path
  to value.
- **Ports inside `adapters/` (base classes next to implementations).** Blurs ownership:
  the interface belongs to the core that needs it, not to the technology that
  implements it.

## Consequences

- The value of each level is measurable (ADR-0005) and gives an adoption plan.
- The demo implements one adapter per port. Others are documented in
  docs/integration.md.
