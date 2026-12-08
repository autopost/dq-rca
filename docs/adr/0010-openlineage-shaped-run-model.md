# ADR-0010: OpenLineage-shaped canonical run model

**Status:** Accepted · **Date:** 2026-12-08

## Context

Host platforms run pipelines on Airflow, dbt, Spark, Flink or custom runners. A bespoke
adapter per framework makes the number of adapters grow linearly with the frameworks
supported.

## Decision

The canonical run model (`domain.runs.PipelineRun`) follows the shape of OpenLineage run
events. Run and change sources sit behind ports (`RunEventSource`, `ChangeEventSource`).
The OpenLineage library itself is not a dependency; only the shape is reused.

## Alternatives considered

- **Per-framework adapters only.** Linear growth, and each adapter re-solves the same
  mapping.
- **Depend on the OpenLineage client and Marquez.** Adds a service to the demo for no
  design benefit.

## Consequences

- One `OpenLineageAdapter` covers everything that already emits OpenLineage (Airflow
  provider, Spark, Flink, `dbt-ol`). Bespoke adapters are needed only for sources
  without OpenLineage support.
- Airflow without OpenLineage provides runs but only limited lineage (declared
  Datasets/Assets); this is documented in the adapter matrix.
- Adapters pull from files rather than accept HTTP pushes; a push receiver is a
  transport change behind the same port.
