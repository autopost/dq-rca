# ADR-0008: Runtime lineage emitted by the pipeline

**Status:** Accepted · **Date:** 2026-12-08

## Context

Lineage drives correlation, origin localization, effective tier, blast radius and
backfill scope. It can be declared by hand, emitted at runtime, or parsed from SQL.

## Decision

The pipeline emits a run event per job execution: run id, job, job version, batch,
inputs and outputs with schema fingerprints (`meta.pipeline_runs`, `meta.run_io`).
Lineage is a view over these facts (`meta.lineage_edges`). The catalog YAML holds only
declared metadata (owners, tiers, contracts).

## Alternatives considered

- **Declared lineage (YAML).** Simple, but describes how the pipeline is *intended* to
  work, not how it *actually ran*, and drifts from reality.
- **Parsed lineage (sqlglot), possibly column-level.** More detail, but parses code
  rather than execution, and adds a dependency and complexity.

## Consequences

- Correlation uses the concrete chain of runs that processed a batch, not a time window.
- `job_version` and `schema_hash` per run become evidence ("the new job version processed
  batch 31", "input schema changed between runs").
- Lineage drift (a job started reading a new source) becomes detectable.
- Declared vs observed metadata is a clean split. Many incidents are a mismatch between
  the two.
- Column-level lineage is out of scope. Dataset-level lineage plus schema fingerprints
  is enough to explain the scenarios.
