# ADR-0018: Learned checks, thresholds and incident lifecycle

**Status:** Accepted · **Date:** 2026-12-09

## Context

ADR-0012 fixed the principle: deterministic checks over aggregate profiles, with
declared rules from contracts and learned rules from a rolling median/MAD baseline.
This record fixes the details that decide how many false alarms the system raises:
which metrics are learned, how the scale is estimated, where the thresholds come from,
and what happens when an anomaly persists for several batches.

## Decision

**Profile content.** Per batch: row count, schema, freshness lag; per column: null
rate and distinct count; numeric columns: min, max, mean, p05/p50/p95; text columns
with at most 50 distinct values: the shares of the top 10 values.

**Learned metrics.** Row count (volume), freshness lag, and per column: null rate,
mean, p50, p95, and the categorical value mix. The mix is compared as the total
variation distance from the baseline's per-value median shares; that distance is itself
scored against the distances of the baseline profiles. Schema drift compares the schema
fingerprint with the previous profile and names added, removed and retyped columns.

**Scale.** Robust z-score `(x - median) / max(1.4826 * MAD, floor)` over the last 20
profiles. Floors prevent a metric that never varies from making every change infinitely
anomalous, and compensate for a MAD estimated from a short history:

| Metric | Floor |
|---|---|
| Row count | 3% of the median |
| Mean, p50 | 5% of the median; 1 unit for integer columns |
| p95 | 10% of the median; 1 unit for integer columns |
| Null rate | 0.5 percentage points |
| Freshness lag | 5 minutes |
| Value mix (total variation) | 0.015 |

Below 50 rows per batch, quantile, null-rate and value-mix checks are skipped: a mart
with one row per country has no meaningful median. Learned checks start after 8
profiles; until then only declared checks and schema drift run.

**Threshold.** `|z| >= 5`. Tuned on seeds 100-109 across all scenarios at L0 and L1;
evaluation uses seeds 1-3, so results are not measured on the data the thresholds were
fitted to.

Tuning on seeds 100-109 (6 fault scenarios + `clean`, 140 runs):

| Round | Change | L1 detected | L1 false alarms | L0 detected | L0 false alarms |
|---|---|---|---|---|---|
| 1 | 1% floor for every statistic | 60/60 | ~2-3 per clean run | 60/60 | ~5-11 per clean run |
| 2 | Per-metric floors; no column statistics below 50 rows | 60/60 | 28 in 70 runs | 60/60 | 42 in 70 runs |
| 3 | Floors for p95, volume and value mix; demo contract `max_null_rate` 0.05 -> 0.08 | **60/60** | **0** | **60/60** | **0** |

Round 3 also shows what lineage buys: at L1 every fault becomes exactly one incident; at
L0 the same faults raise 3-8 separate incidents per run (one per affected dataset and
window), except the null bug, which only affects staging. The one false alarm source
that was not a threshold, a contract tighter than the data's normal noise, was fixed
in the catalog, not in the detector.

**Declared findings** are scored 1-10 by relative excess over the declared limit. The
score ranks findings and breaks origin ties; it does not set severity (ADR-0002, P8).

**Incident labelling.** An incident's anomaly type is taken from its origin's findings
by precedence: schema drift, freshness, volume, uniqueness, null rate, distribution,
range, outlier. Structural and arrival problems explain content anomalies, not the
other way round.

**Persistent anomalies.** A new incident continues an open one (last seen within 3h)
when both have the same origin and share at least one finding signature
(dataset, check, column) at the origin. The batch is attached to the open incident
(`ongoing_batches`) and no new incident, diagnosis or notification is created.

## Alternatives considered

- **Mean and standard deviation.** Skewed by the anomalies they should detect.
- **One relative floor for everything.** 1% was too low for sample medians (false
  alarms in clean runs); 5% for volume would hide a regional outage's volume drop. The
  outage is caught by the value-mix check either way.
- **Seasonal baselines** (same hour last week). The simulated data is stationary;
  out of scope (ADR-0012).
- **Dedup by origin only.** Merges unrelated anomalies at the same dataset.
- **Dedup by exact incident type.** A persistent rename shows schema drift only in the
  first batch and null rates afterwards, so it would open a second incident.

## Consequences

- Detection is explainable per finding: metric, value, baseline median, z-score.
- Small anomalies (a 10% shift in a median) are deliberately not flagged. The system
  is tuned for incidents worth a human's attention, not for maximum sensitivity.
- Thresholds are configuration (`DetectionConfig`), not code.
