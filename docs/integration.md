# Integrating DQ-RCA into an Existing Data Platform

This document describes what DQ-RCA needs from a host platform, how it connects,
and how to adopt it incrementally. The demo in this repository runs against a
synthetic pipeline, but every dependency on that pipeline sits behind a port, so
the same core runs unchanged against a real platform.

> **Design principle:** DQ-RCA is a *consumer of metadata*, not a component of the
> pipeline. It never sits on the data critical path, never writes to the observed
> warehouse, and never sends row-level data to the LLM by default.

---

## 1. What DQ-RCA consumes, owns, and produces

### Inputs (ports)

| # | Input | Purpose | Port | Demo implementation | Real-world sources |
|---|---|---|---|---|---|
| 1 | **Observed data** (aggregates only) | Profiles (row count, null rate, quantiles, schema) for detection | `WarehouseProfiler` | Postgres SQL | Postgres, Snowflake, BigQuery, Redshift, Athena (dialect-specific profiling queries) |
| 2 | **Runs & lineage** | Correlation, origin localization, blast radius, backfill scope | `RunEventSource` | Native runner | OpenLineage (Airflow, Spark, Flink, `dbt-ol`), dbt artifacts |
| 3 | **Change events** | Candidate root causes | `ChangeEventSource` | Synthetic | GitHub/GitLab deployments, Flyway/Liquibase, ArgoCD, Terraform |
| 4 | **Declared metadata** (owners, tiers, data contracts) | Severity, declared checks, routing | `CatalogSource` | `catalog.yaml` | DataHub, OpenMetadata, Glue Data Catalog, dbt `schema.yml` contracts |
| 5 | **Human input** | Context answers (HITL #1), approvals (HITL #2) | `HumanGate` | CLI `resume` | Slack interactive messages, web UI |

### Owned state (DQ-RCA's own store, separate from the observed warehouse)

- `dq.profile_history`: baselines for learned checks
- incidents, diagnoses, remediation plans
- LangGraph checkpoints (durable HITL interrupts)

In the demo, DQ-RCA's store and the observed tables share one Postgres instance for
convenience. In a real deployment they are **separate**: DQ-RCA has read-only access
to the warehouse and read-write access only to its own store.

### Outputs

| Port | Demo | Real-world |
|---|---|---|
| `IncidentSink` | Markdown report, stdout | Slack, PagerDuty, Jira |

```mermaid
flowchart LR
  subgraph EXT["Host platform"]
    WH[("Warehouse")]
    ORCH["Airflow / dbt / Spark<br/>(OpenLineage)"]
    GIT["Git / CI-CD / migrations"]
    CAT["Data catalog / contracts"]
    CHAT["Slack / Jira / PagerDuty"]
  end

  subgraph GD["DQ-RCA (separate service)"]
    P1[WarehouseProfiler] & P2[RunEventSource] & P3[ChangeEventSource] & P4[CatalogSource] --> CORE["DQ-RCA graph"]
    CORE <--> OWN[("own store:<br/>profile_history · incidents · checkpoints")]
    CORE --> S1[IncidentSink]
    CORE <--> S2[HumanGate]
  end

  WH -- "read-only, aggregates" --> P1
  ORCH --> P2
  GIT --> P3
  CAT --> P4
  S1 --> CHAT
  S2 <--> CHAT
```

---

## 2. Incremental adoption: integration levels L0–L3

DQ-RCA is useful from the first level, and each level after that improves it.
The eval suite runs the same fault scenarios at each level (ablation), so what each
level adds is measured.

| Level | Connect | DQ-RCA can | Effort on the host side |
|---|---|---|---|
| **L0** | Read-only warehouse access + catalog YAML (tiers, contracts) for key tables | Detection; severity by declared tier; signature-based diagnosis (degraded mode) | Hours |
| **L1** | + run events (OpenLineage provider in Airflow, `dbt-ol run`) | Cross-table correlation, origin localization, effective tier, blast radius, backfill scope | Enable a provider / swap a CLI wrapper |
| **L2** | + change events (deployments, migrations) | Attribution to a specific change ("deploy X processed batch N") | Webhook or CI/CD polling |
| **L3** | + Slack/Jira sinks and interactive HITL | Fits into the existing on-call workflow | Integration setup |

### Tiers

A **tier** is a dataset's criticality class, declared by its owner in the catalog.

| Tier | Meaning | Example | DQ-RCA response |
|---|---|---|---|
| tier-1 | External, financial, or regulatory reporting; SLA-bound | `mart.daily_revenue` → CFO dashboard | Page on-call; HITL approval required |
| tier-2 | Internal analytics, product dashboards | `mart.customer_segments` | Ticket + channel report |
| tier-3 | Technical, intermediate, exploratory | `raw.*`, `staging.*` | Channel report, no escalation |

**Effective tier** (L1+): `max(declared tier, declared tiers of all downstream consumers)`.
A tier-3 raw table feeding a tier-1 mart is treated as tier-1. At L0, without lineage,
effective tier equals declared tier, so an issue in an upstream technical table is
**under-prioritized**. This is the main reason to move to L1.

### What L0 does without lineage

| Stage | Behavior at L0 | Limitation |
|---|---|---|
| Batch definition | Time-based: catalog declares a load-time column (`loaded_at`) and a grain; DQ-RCA profiles the latest window. Fallback: whole-table snapshots compared by delta | Coarser than run-based batches |
| Trigger | Timer only | No event-driven checks |
| Monitor | **Fully functional**: declared + learned checks per table | None. Detection does not depend on lineage |
| Classifier | One incident per table; incidents in the same window are tagged *possibly related* but never merged | Alert storms for cascading failures; severity uses declared tier only |
| Diagnoser | Signature-based: reasons over the finding, the table's own profile history across columns, samples, and catalog metadata (e.g. ×100 shift → unit change; ×2 rows with duplicate keys → reload; dropped + similar new column → rename) | Cannot tell whether a symptom originated locally or upstream; lower confidence → more HITL questions (the human acts as the change source) |
| Proposer | Local containment and correction | Backfill scope unknown; the plan states this explicitly |
| Report | Header states `Integration level: L0 (degraded: no lineage, no change events)` | DQ-RCA reports its own limits instead of hiding them |

Minimal L0 catalog entry:

```yaml
datasets:
  raw.orders:
    owner: team-orders
    tier: tier-3
    batch:
      time_column: loaded_at
      grain: 1h
    contract:
      freshness_sla: 2h
      columns:
        order_id:    { type: text,    nullable: false, unique: true }
        customer_id: { type: text,    nullable: false }
        amount:      { type: numeric, min: 0, max: 10000 }
```

### Scaling the catalog

The demo catalog is a hand-written YAML file. On a large platform, most of it should
not be written by hand (ADR-0015):

| Metadata | Where it comes from | Written by hand? |
|---|---|---|
| Datasets, columns, types | Warehouse `information_schema`, profiler | No |
| Lineage | Run events (OpenLineage, dbt artifacts) | No |
| Owners | Existing catalog, dbt `meta`, code ownership | Usually not |
| Tier, SLA, contracts, PII | Data contracts next to the producer's code, or catalog tags | Yes, for consumer-facing datasets only |

- **Declaration is optional.** An undeclared dataset gets the catalog `defaults`
  (owner `unassigned`, tier-3, `loaded_at` batches, no contract) and is still monitored
  by learned checks.
- **Tier the consumer edge.** Tag marts, dashboards and ML features; upstream datasets
  inherit criticality through the effective tier.
- **Reuse the existing catalog.** `CatalogSource` is a port: read DataHub, OpenMetadata
  or dbt `schema.yml` instead of maintaining a second copy.
- **Stretch:** `dq-rca catalog suggest` drafts contracts from learned baselines for the
  owning team to review.

---

## 3. Triggers

| Trigger | Source | Covers |
|---|---|---|
| **Event** | Run completed (`RunEventSource`) | Checks on the run's output datasets |
| **Timer** | Scheduler | Freshness and late arrival. A batch that never arrives emits no event, so it can only be detected by a timer |

An event-only deployment cannot detect late or missing data.
The demo emulates both with `dq-rca run --batch N` and `dq-rca tick`.

---

## 4. Security and data access

- **Least privilege:** read-only warehouse role; write access only to DQ-RCA's own store.
- **Aggregates only for detection:** profiling queries return statistics, never rows.
- **No row data to the LLM by default:** agents see metadata, profiles, lineage, and change events.
- **The single row-level path** is the Diagnoser's `sample_rows` tool. It is disabled by
  policy for tagged datasets (e.g. `pii: true` in the catalog), enforces a row limit,
  and masks configured columns. This addresses data-residency concerns when using a hosted LLM.
- **Propose, never apply:** DQ-RCA does not execute remediations. Generated SQL is
  validated with `EXPLAIN` inside a rolled-back transaction and handed to a human.

---

## 5. Adapter matrix

| Port | Implemented | Stretch | Documented only |
|---|---|---|---|
| `WarehouseProfiler` | Postgres | | Snowflake, BigQuery, Redshift |
| `RunEventSource` | Native runner | dbt artifacts (`manifest.json`, `run_results.json`) | OpenLineage events (covers Airflow, Spark, Flink, `dbt-ol`); Airflow REST API without OpenLineage (runs only; lineage limited to declared Datasets/Assets) |
| `ChangeEventSource` | Synthetic | | GitHub/GitLab deployments, Flyway, ArgoCD |
| `CatalogSource` | YAML | | DataHub, OpenMetadata, Glue Data Catalog, dbt `schema.yml` |
| `IncidentSink` | Markdown / stdout | | Slack, PagerDuty, Jira |
| `HumanGate` | CLI | | Slack interactive, web UI |

**Why OpenLineage-shaped canonical models:** one `OpenLineageAdapter` covers every
system that already emits OpenLineage, so the number of adapters does not grow with
the number of supported frameworks. Bespoke adapters are needed only for sources
without OpenLineage support.

---

## 6. Integration checklist

- [ ] **L0:** read-only warehouse role created; DQ-RCA store provisioned
- [ ] **L0:** catalog `defaults` set; entries for consumer-facing tables: owner, tier, contract
- [ ] **L0:** timer trigger scheduled (freshness cadence ≤ smallest SLA)
- [ ] **L1:** OpenLineage enabled in the orchestrator (Airflow provider / `dbt-ol`)
- [ ] **L1:** `RunEventSource` configured; event trigger enabled
- [ ] **L2:** deployment and migration events routed to `ChangeEventSource`
- [ ] **L3:** `IncidentSink` and `HumanGate` connected to chat / ticketing
- [ ] **Security:** PII datasets tagged; `sample_rows` policy reviewed
