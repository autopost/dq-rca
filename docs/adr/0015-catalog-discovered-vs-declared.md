# ADR-0015: Catalog: discovered vs declared metadata

**Status:** Accepted · **Date:** 2026-12-08

## Context

The demo catalog (`config/catalog.yaml`) is written by hand. On a platform with
hundreds of pipelines, hand-written metadata for every dataset does not scale and
drifts from reality. Requiring a declaration for every dataset would also make
adoption all-or-nothing: an undeclared table would be invisible to DQ-RCA.

Catalog metadata falls into two kinds:

- **Discoverable facts:** datasets, columns and types, lineage, often owners. These
  exist in the warehouse (`information_schema`), in run events (OpenLineage), in dbt
  artifacts and in existing catalogs (DataHub, OpenMetadata, Unity Catalog, Glue).
- **Declared intent:** tier, freshness SLA, value ranges, nullability promises, PII.
  No system can infer that a table feeds financial reporting. Someone has to say so.

## Decision

1. **Discover what can be discovered; declare only intent.** Lineage is never declared
   (ADR-0008). Schemas are observed by the profiler. The catalog carries only intent.
2. **Declaration is optional per dataset.** `Catalog.spec()` returns the declared spec
   or one built from `defaults` (owner `unassigned`, tier-3, `loaded_at` batches, no
   contract). An undeclared dataset is still profiled and checked by learned rules
   (ADR-0012).
3. **Declare tiers at the consumer edge.** Teams tag the few assets people consume
   (marts, dashboards, ML features). Upstream datasets inherit criticality through the
   effective tier over lineage (ADR-0011).
4. **`CatalogSource` is a port.** The YAML file is one adapter. A real deployment reads
   an existing catalog or dbt `schema.yml` contracts kept next to the producer's code,
   optionally layered with YAML overrides.

## Alternatives considered

- **Mandatory declaration for every dataset.** Strict and explicit, but does not scale
  and silently drops undeclared tables from monitoring.
- **Fully inferred catalog.** No manual work, but tiers and SLAs cannot be inferred;
  severity would be meaningless.
- **DQ-RCA as the system of record for contracts.** Would compete with the platform's
  catalog. DQ-RCA consumes metadata; it does not own it.

## Consequences

- Adoption is incremental: an empty catalog still gives learned-check detection.
- An undeclared dataset's incidents report owner `unassigned` and tier-3 unless an
  effective tier raises it. The report shows that the spec came from defaults.
- Declared contracts make checks stricter; their absence never disables detection.
- **Stretch:** `dq-rca catalog suggest` turns learned baselines (observed ranges, null
  rates, uniqueness) into a draft contract for the owning team to review. Humans approve
  contracts instead of writing them from scratch.
