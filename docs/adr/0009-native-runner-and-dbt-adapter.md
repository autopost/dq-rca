# ADR-0009: Native pipeline runner; dbt via an artifacts adapter

**Status:** Accepted · **Date:** 2026-12-08

## Context

The simulated pipeline needs a transformation runner. dbt is the industry default and
would make the test bench look realistic.

## Decision

Use a minimal native runner (execute SQL, record a run event). Add a
`DbtArtifactsAdapter` as a stretch goal: it maps `manifest.json` and `run_results.json`
into the canonical run model and is tested on fixture artifacts, without dbt-core as a
dependency.

## Alternatives considered

- **dbt-core as the pipeline.** A heavy dependency with its own project layout and
  version cycle, used for a handful of transformations. Its manifest lineage is
  compile-time, not runtime, so ADR-0008 would still need `openlineage-dbt` on top.
  Injecting transformation bugs would require `vars` and conditional logic in models.
  dbt tests would also overlap with the Monitor and blur positioning.

## Consequences

- The bench stays small, and the focus stays on DQ-RCA.
- Full control over fault injection, including transformation-version changes.
- The adapter demonstrates that DQ-RCA consumes dbt metadata, which answers
  "why not dbt / Elementary": those tools detect; DQ-RCA diagnoses and proposes, and
  consumes metadata from whatever runs the pipeline.
