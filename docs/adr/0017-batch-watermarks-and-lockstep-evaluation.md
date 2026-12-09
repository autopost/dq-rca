# ADR-0017: Batch watermarks and lockstep evaluation

**Status:** Accepted · **Date:** 2026-12-09

## Context

A batch is not complete at one moment. Its datasets are produced by several runs, and
some may be late or missing. Profiling is cheap and can happen on every run, but
classification must see the whole batch. Otherwise a late source shows up as a
downstream symptom first and as its cause hours later, as two unrelated incidents.

Evaluation adds a second question: how do we run DQ-RCA against a simulated history
so that it sees the platform as it was at each moment, not as it is at the end?

## Decision

**Watermarks (L1+).** Each completed run triggers profiling and checks of its outputs
(the Monitor). A batch opens with its first run; its watermark is
`opened_at + settle` (default 1h, the allowed lateness). When the watermark passes:

1. Datasets that produced output in earlier batches but not in this one get a
   "missing" freshness finding. Its observed lag is a lower bound (`now - opened_at`),
   compared one-sided with the learned arrival lag.
2. All findings of the batch are classified together.

A run that arrives after the watermark re-profiles its outputs, replacing the
"missing" finding with real ones, and re-classifies the batch. Deduplication (ADR-0018)
attaches the result to the existing incident.

**Timer windows (L0).** Without run events, each declared table is cut into windows of
its catalog grain on its time column. A window is profiled once `window_end + settle`
has passed. Freshness lag is the time from the latest record to the time of profiling.

**Lockstep evaluation.** The harness advances the simulated pipeline and DQ-RCA on one
clock, in 5-minute steps: execute everything the pipeline has scheduled up to `t`,
then let DQ-RCA react at `t`. DQ-RCA reads time only through the `Clock` port.

## Alternatives considered

- **Classify on every run, merge incidents later.** Fast first signal, but merging
  incidents is harder to explain than waiting, and severity would change over time.
- **Classify after a fixed delay per dataset (its freshness SLA).** Slow: a mart with a
  6h SLA would delay every incident by 6 hours.
- **Replay after the simulation finishes, profiling "as of" a time** (`loaded_at <= t`).
  Rows are append-only, so the row view would be exact, but the schema would not: a
  column added by a rename shows up in every earlier batch's profile, and schema drift
  disappears. This was the first design (P2) and was replaced during implementation.

## Consequences

- Classification latency is bounded by `settle`, and lateness up to `settle` is
  absorbed without false alarms.
- The "missing" check needs history (`min_history` batches) and only knows datasets it
  has seen produced. A dataset that is retired keeps being reported missing until the
  runtime is restarted; acceptable for the demo.
- Batch state lives in memory in the runtime process. Persisting it in the store is a
  straightforward extension for a production deployment.
- The eval harness is the only module that imports both the generator and the core.
- One scenario run takes about 7 seconds; most of it is the simulated pipeline itself.
