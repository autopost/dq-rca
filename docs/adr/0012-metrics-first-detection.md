# ADR-0012: Metrics-first detection; no row data to the LLM

**Status:** Accepted · **Date:** 2026-12-08

## Context

Detection could scan rows, or work on aggregates. LLMs could be used for numeric anomaly
detection. Enterprise adoption depends on what data leaves the warehouse.

## Decision

- Profiles (row count, freshness, null rates, quantiles, schema fingerprint) are computed
  inside the warehouse by aggregate SQL and stored per batch.
- Detection is deterministic: declared checks from contracts, and learned checks against
  a rolling median/MAD baseline (robust to contamination by past anomalies). Cold start
  uses declared checks only.
- LLMs never do numeric detection, and receive metadata and aggregates only. The single
  row-level path is the Diagnoser's `sample_rows` tool, limited and masked, and disabled
  for PII-tagged datasets.

## Alternatives considered

- **Row-level scanning.** Cost scales with data volume and moves data out of the
  warehouse.
- **LLM-based numeric detection.** Non-deterministic, expensive, and worse than simple
  statistics at this task.
- **Mean/std baselines.** Easily skewed by the anomalies they should detect.

## Consequences

- Detection cost is roughly independent of data volume, and fully unit-testable.
- Data-residency concerns with a hosted LLM are addressed by design.
- Seasonality (day-of-week) and ML detectors are out of scope.
