# ADR-0016: Synthetic pipeline and fault injection

**Status:** Accepted · **Date:** 2026-12-08

## Context

Evaluation needs ground truth (ADR-0005): we must know the origin and cause of every
incident. That requires a pipeline we control and faults we inject. How faults are
injected decides whether the scenarios test anything. If symptoms are painted onto
tables directly, the lineage and run events would not reflect them, and a diagnoser
could only pattern-match on the painted symptom.

## Decision

**G1. Inject faults where they happen in reality.** Source faults change what a source
system delivers (rename, unit change, regional outage). Runner faults change when and
how often a load runs (re-run, late delivery). Job faults deploy a buggy release of a
transformation. Downstream symptoms are never injected; they emerge as the pipeline
processes the batch. The injection target is therefore the expected origin.

**G2. Simulated clock.** Batch `n` covers `[t0 + n·1h, t0 + (n+1)·1h)`. Every
timestamp comes from this clock. All job executions are scheduled on it and executed in
time order, so a late load interleaves with later batches as it would in a scheduler.
DQ-RCA will read time through a `Clock` port, never from `now()`.

**G3. Stdlib randomness.** `random.Random` with string seeds and independent streams:
`data:{seed}` (shared by all scenarios, so each scenario with the same seed has an
identical baseline), `changes:{scenario}:{seed}`, `{scenario}:{seed}:params`. No numpy
or Faker. Distributions are stationary; there is no seasonality.

**G4. ELT write path.** Loaders land feeds with `COPY` and evolve the table schema for
new fields, as managed ingestion tools do. Staging and marts are SQL jobs inside the
warehouse (`INSERT … SELECT`), each processing one `batch_id`.

**G5. Runtime run events.** Each job declares its inputs and outputs, as an OpenLineage
integration does for an operator. The runner records the run in the same transaction as
the job's writes, with the schema fingerprint observed at run time.

**G6. Background change noise.** Routine changes occur across the whole run (about one
per four batches); planted distractors sit near the onset, off the causal path. Routine
changes to the causal target are suppressed in the batches around the onset so the
ground truth stays unambiguous. Deploy events drive job versions, so the change log and
`pipeline_runs.job_version` agree by construction.

**G7. The generator is isolated from the DQ-RCA core.** It plays the observed system:
it writes plain strings, never imports `dq_rca` outside `dq_rca.generator`, and a test
enforces this. The eval harness maps ground-truth strings to the domain enums.

## Alternatives considered

- **Mutate tables after loading.** Simple, but symptoms would not propagate, run events
  would not show schema changes, and the lineage would not explain anything.
- **Wall clock with `sleep`.** Realistic, but slow and non-deterministic; freshness
  scenarios would be flaky.
- **Python transformations with `executemany`.** Simpler in one language, but further
  from how modern pipelines run, and a buggy release could not be a changed SQL file.
- **Lineage parsed from SQL.** More automatic, but parses intent rather than recording
  execution (ADR-0008).
- **Distractors only near the onset.** A diagnoser could learn "any change near the
  anomaly is the cause".

## Consequences

- One scenario run (about 35 batches, 20k orders) takes a few seconds; the full eval
  matrix (7 scenarios × 3 seeds) is fast enough to run in CI.
- Marts are incremental, per-batch contributions, not full rebuilds. This keeps each
  batch's profile meaningful and is stated as a scope limitation.
- Some realistic effects follow from G1 without extra code: payments for orders a broken
  feed did not deliver are silently dropped by the staging join; an empty
  `customer_id` empties `customer_segments`.
- No seasonality means a learned baseline over recent batches is sufficient. Seasonal
  baselines are out of scope.
- Only one fault per scenario. Concurrent faults are a possible extension.
