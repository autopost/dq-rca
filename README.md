<p align="center"><img src="docs/assets/social-preview.png" alt="DQ-RCA: from a data-quality alert to a grounded diagnosis and a checked fix" width="100%"></p>

# DQ-RCA — Root-Cause Analysis for Data-Quality Incidents

[![CI](https://github.com/autopost/dq-rca/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/autopost/dq-rca/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)

DQ-RCA watches a data pipeline, detects data-quality incidents (schema drift, null and
distribution shifts, volume and freshness problems), finds the probable root cause, and
proposes a remediation plan that a human reviews and applies.

The split of responsibilities is the core idea:

- **Deterministic code** does everything statistics and graphs can do: profiling,
  detection, correlation of findings over lineage, severity, deduplication, and every
  check on the agents' output.
- **LLM agents** (LangGraph, any chat model; evaluated on Claude Haiku) do the part
  that needs reasoning: *why* it broke, from runs, lineage and recent changes, and
  *how* to fix it. Every claim must
  cite evidence that exists, and every SQL statement must pass a policy check and
  `EXPLAIN` before a human sees it.
- **Humans** answer when the agent is unsure and approve plans for severe incidents.
  DQ-RCA never applies a fix.

Measured on 7 injected-fault scenarios × 3 seeds, with no human help: the root cause is
found in **15–17 of 18 faults** in every configuration, with **0 false alarms**, at
**$0.003–0.006 per incident** ([results](#evaluation)).

## Architecture

```mermaid
%%{init: {"flowchart": {"rankSpacing": 35, "nodeSpacing": 40}}}%%
flowchart LR
  subgraph HOST["Observed platform (simulated)"]
    SP[" "]
    CAT["Catalog<br/>tiers ·<br/>contracts"]
    RUNS["Run events<br/>OpenLineage"]
    WH[("Warehouse")]
    CHG["Change<br/>events"]
  end

  subgraph DQ["DQ-RCA"]
    subgraph DET["Detection (no LLM)"]
      PROF["Profiler<br/>per batch,<br/>aggregates<br/>only"]
      MON["Monitor<br/>declared +<br/>learned<br/>checks"]
      CLS["Classifier<br/>correlation ·<br/>severity ·<br/>dedup"]
      PROF --> MON --> CLS
    end

    subgraph GRAPH["Incident graph (LangGraph)"]
      LLM{{"LLM<br/>any chat<br/>model"}}
      EVD["Evidence<br/>prefetch +<br/>read-only<br/>tools"]
      DIAG["<b>Agent 1</b><br/>Root-Cause<br/>Diagnoser"]
      GRD["Grounding<br/>check"]
      PROP["<b>Agent 2</b><br/>Remediation<br/>Proposer"]
      VAL["SQL check<br/>policy +<br/>EXPLAIN<br/>on warehouse"]
      EVD --> DIAG --> GRD --> PROP --> VAL
      DIAG -. "tools,<br/>budget K" .-> EVD
      GRD -. "retry" .-> DIAG
      VAL -. "retry" .-> PROP
      DIAG <-. "calls" .-> LLM
      LLM <-. "calls" .-> PROP
    end

    STORE[("Own store")]
    CLS -- "incident" --> EVD
    DET --> STORE
    GRAPH <--> STORE
  end

  CAT --> MON
  CAT ~~~ EVD
  SP ~~~ PROP
  WH --> PROF
  HOST -- "runs · changes ·<br/>catalog" --> EVD
  VAL --> SINK["Report"]
  HUMAN["Human<br/>gate"]
  GRD -. "unsure" .-> HUMAN
  VAL -. "SEV2+" .-> HUMAN

  classDef agent fill:#f3e8ff,stroke:#7c3aed,stroke-width:2px,color:#1f1147
  classDef model fill:#ede9fe,stroke:#7c3aed,color:#1f1147
  classDef check fill:#ecfdf5,stroke:#059669,color:#052e1c
  class DIAG,PROP agent
  class LLM model
  class GRD,VAL check
  style SP fill:none,stroke:none
  style HOST fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e
  style DQ fill:#f8fafc,stroke:#94a3b8,color:#0f172a
  style DET fill:#e2e8f0,stroke:#64748b,color:#0f172a
  style GRAPH fill:#e2e8f0,stroke:#64748b,color:#0f172a
```

The LLM appears in exactly two places, the purple nodes. **Agent 1, the Root-Cause
Diagnoser**, reads the evidence, may call read-only tools within a budget, and submits a
diagnosis with citations. **Agent 2, the Remediation Proposer**, turns a grounded
diagnosis into a plan with SQL. Each agent's output passes a deterministic check (green)
before anything moves on: the grounding check for the diagnosis, the SQL policy and
`EXPLAIN` for the plan. A failed check goes back to the agent as a critique. Everything
else, detection included, is plain code. Profiling runs when a batch is complete: on
run events with a watermark for late data (L1+), or on time windows without them (L0).
DQ-RCA's own store holds profile history,
incidents, reports and the LangGraph checkpoints; reports go to Markdown in the demo.

Everything outside the core sits behind a port (`src/dq_rca/ports/`): warehouse
profiler, run events, change events, catalog, row sampler, SQL validator, store, sinks
and the human gate. The simulated pipeline is just one set of adapters; how to connect a
real platform (OpenLineage, dbt artifacts, DataHub, Slack) is in
[docs/integration.md](docs/integration.md).

### Detection is deterministic

Profiles hold aggregates only: row counts, null rates, quantiles, schemas, lateness
([ADR-0012](docs/adr/0012-metrics-first-detection.md)). The Monitor runs checks declared
in data contracts and checks learned from profile history with tuned thresholds
([ADR-0018](docs/adr/0018-learned-checks-and-incident-lifecycle.md)). The Classifier
groups findings of one batch over lineage, picks the origin dataset (the most upstream
one with a finding), computes the blast radius and severity from catalog tiers, and
deduplicates persistent faults into one incident
([ADR-0002](docs/adr/0002-deterministic-classifier.md)). No LLM is involved, so
detection is reproducible and costs nothing.

### The incident graph

Each incident gets its own durable LangGraph thread with a Postgres checkpointer
([ADR-0019](docs/adr/0019-incident-graph-per-thread.md)). A pause for a human survives
process restarts; the simulation keeps running meanwhile.

```mermaid
flowchart TD
  S0(("start")) --> PRE["prefetch<br/>deterministic evidence"]
  PRE --> DIAG["diagnose<br/>Agent 1 · LLM"]
  DIAG -- "tool calls<br/>budget K" --> TOOLS["tools<br/>read-only"]
  TOOLS --> DIAG
  DIAG -- "submit_diagnosis" --> GROUND{"ground<br/>citations exist?"}
  GROUND -- "no: critique, retry" --> DIAG
  GROUND -- "retries exhausted" --> ESC["escalate"]
  GROUND -- "confidence below 0.6" --> ASK1["HITL 1<br/>ask for context"]
  ASK1 --> DIAG
  GROUND -- "grounded" --> PROP["propose<br/>Agent 2 · LLM"]
  PROP --> VAL{"validate<br/>SQL policy + EXPLAIN"}
  VAL -- "invalid: critique, retry" --> PROP
  VAL -- "SEV2+" --> ASK2["HITL 2<br/>approval"]
  ASK2 -- "rejected once: revise" --> PROP
  VAL -- "below SEV2" --> REP["report"]
  ASK2 -- "approved / rejected twice" --> REP
  ESC --> REP
  REP --> DONE(("done"))

  classDef agent fill:#f3e8ff,stroke:#7c3aed,stroke-width:2px,color:#1f1147
  classDef check fill:#ecfdf5,stroke:#059669,color:#052e1c
  class DIAG,PROP agent
  class GROUND,VAL check
```

- **Hybrid diagnosis** ([ADR-0003](docs/adr/0003-hybrid-diagnoser.md)). A deterministic
  prefetch gathers the evidence that is always relevant (findings, lineage, runs, recent
  changes, catalog entries). Read-only tools (`get_profile_history`, `get_run_details`,
  `compare_schemas`, `get_upstream_profile`, `sample_rows`) let the model dig further,
  under a hard budget K enforced by the graph, not by the prompt.
- **Grounding.** Every evidence item has an id. The diagnosis must cite ids that exist;
  a citation that does not is sent back as a critique, and after two retries the
  incident escalates to a human instead of reporting a guess. Format errors are counted
  apart from hallucinations
  ([ADR-0021](docs/adr/0021-eval-harness-and-structured-output.md)).
- **Remediation is proposed, never applied**
  ([ADR-0013](docs/adr/0013-propose-never-apply.md),
  [ADR-0020](docs/adr/0020-remediation-validation-and-approval.md)). Plans have
  containment, correction and prevention phases. SQL must be one DML statement with no
  DDL, any `UPDATE` or `DELETE` needs a containment step, and every statement is
  `EXPLAIN`ed in a read-only transaction that is rolled back. Actions still failing
  after retries are downgraded to escalations, not dropped. Non-SQL fixes, such as
  re-running a job for one batch or tenant, are free text that only the reviewer checks
  ([limitations](docs/investigation.md#7-limitations)).
- **Late data revises the incident**
  ([ADR-0022](docs/adr/0022-incident-revision-on-late-data.md)). An outage and a delay
  look identical until the data arrives; when it does, the incident gets a new revision
  and is diagnosed again on its own thread.

Step by step, with the evidence ids, the checks and the approval commands:
[docs/investigation.md](docs/investigation.md). Terms are defined in the
[glossary](docs/glossary.md).

### Integration levels

DQ-RCA is useful with only read access to the warehouse, and gets better as the host
connects more metadata ([ADR-0011](docs/adr/0011-ports-and-integration-levels.md)):

| Level | Connects | Adds |
|---|---|---|
| L0 | Warehouse (read-only) + catalog YAML | Detection, severity, diagnosis from signatures |
| L1 | + run events (OpenLineage, dbt) | Origin localization, blast radius, backfill scope |
| L2 | + change events (deploys, migrations) | Attribution to the specific change |
| L3 | + Slack, Jira | Fits into the on-call workflow |

The evaluation runs every scenario at L0, L1 and L2, so what each level adds is measured,
not claimed.

## Evaluation

Each scenario injects one fault where it would really happen: a producer renames a
field, a job bug nulls a column, a partner feed stops, a loader runs twice, a unit
changes, data arrives late. A `clean` scenario has no fault and measures false alarms.
Ground truth is written by the simulator and read only by the harness, after the run
([ADR-0005](docs/adr/0005-ground-truth-evaluation.md),
[docs/evaluation.md](docs/evaluation.md)).

Second full run, `claude-haiku-5-5`, 7 scenarios × 3 seeds, humans simulated (no context
answers, plans approved). K is the tool budget:

| Config | RCA top-1 | RCA top-3 | Change attribution | Grounded w/o retry | Plan valid 1st try | Cost |
|---|---|---|---|---|---|---|
| L0/K0 | 17/18 | 18/18 | n/a | 67/67 | 57/66 | $0.194 |
| L0/K5 | 16/18 | 17/18 | n/a | 48/67 | 49/65 | $0.292 |
| L1/K5 | 17/18 | 17/18 | n/a | 18/21 | 5/20 | $0.125 |
| L2/K0 | 15/18 | 17/18 | 8/9 | 20/21 | 15/20 | $0.070 |
| L2/K5 | 16/18 | 17/18 | 9/9 | 21/21 | 11/21 | $0.111 |

What it shows, and what it does not:

- With three seeds per scenario, a difference of one or two faults between
  configurations is noise. The result is that every configuration finds the cause; the
  ablation does not rank them.
- Integration pays off in cost and noise rather than accuracy: at L0 one fault opens
  3.7 incidents on average (a storm along lineage); at L1+ exactly one.
- First-try plan validity varies from run to run: L1/K5 had 5/20 in this run and 16/20
  in a repeat, so its differences between configurations are noise. After retries 191 of
  192 plans have all three phases (containment, correction, prevention). The checks
  catch real errors: job commands (`RERUN`, `REBUILD`) or prose written as SQL, several
  statements in one action, a column taken from the wrong table, missing fields.
- The first full run scored 9–16 of 18; its analysis, and the two fixes it led to, are in
  [ADR-0021](docs/adr/0021-eval-harness-and-structured-output.md).
- The scenarios are synthetic and few. They test the reasoning chain end to end; they
  are not a benchmark of a production platform.

Full tables, per-scenario breakdown and raw outcomes:
[evals/results/](evals/results/2026-12-10_claude-haiku-5-5/summary.md).

## Running it

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make install   # dependencies
make up        # PostgreSQL with schema from sql/
make check     # lint, type check, unit and graph tests (no database, no API key)
make test-integration                     # simulated pipeline end to end (needs `make up`)
```

See it work without an API key, replaying recorded model responses through the real
graph (all checks still run):

```bash
make demo                                 # column_rename, seed 1, L2
make demo SCENARIO=late_arrival SEED=2    # reports land in reports/
```

The simulated pipeline and deterministic detection, no LLM:

```bash
uv run dq-rca sim list                                     # scenarios and their true causes
uv run dq-rca detect column_rename --seeds 1               # incidents and their findings
uv run dq-rca detect all --seeds 1-3 --level L0 --level L1 # detection summary per level
```

Investigate on the live model (`ANTHROPIC_API_KEY` in `.env`, about $0.005 per
incident). Incidents that need a human pause durably; answer them afterwards:

```bash
uv run dq-rca investigate column_rename --seed 1 --level L2
uv run dq-rca incidents                                     # status, and what each waits for
uv run dq-rca report 'inc:b0031:raw.orders'                 # the full report as Markdown
uv run dq-rca resume 'inc:b0031:raw.orders' --reject "repair b0031 with a SQL backfill"
uv run dq-rca resume 'inc:b0031:raw.orders' --approve
```

Run the evaluation (resumable; stops at a budget in USD):

```bash
make eval BUDGET=3.0
```

## Testing without a model

Graph tests drive the agents with a scripted chat model that returns predefined tool
calls, so every branch (tool budget, grounding retries, escalation, both human
interrupts, plan revision) is tested deterministically in CI without a key
([ADR-0004](docs/adr/0004-llm-substitutes.md)). Integration tests run the simulated
pipeline end to end against PostgreSQL.

## Repository layout

```
config/            catalog.yaml (owners, tiers, data contracts), scenarios/ (fault injection)
sql/               schema, split by owner: pipeline, meta, state, simulation
src/dq_rca/
  domain/          Pydantic contracts shared by all components; no I/O
  ports/           interfaces to the outside world
  adapters/        port implementations (Postgres, YAML catalog, Claude, replay, ...)
  generator/       synthetic pipeline and fault injection (the observed system)
  detection/       Monitor: declared and learned checks over profiles
  classification/  Classifier: correlation over lineage, severity, deduplication
  runtime/         when to profile and classify: run events, watermarks, revisions
  agents/          Diagnoser (prefetch, tools, grounding), Remediation-Proposer, SQL policy
  graph/           incident graph: one LangGraph thread per incident
  reporting/       incident reports
  evaluation/      eval harness and metrics
evals/             eval results and recorded responses for the demo
tests/             unit, graph and integration tests
docs/              ADRs, glossary, investigation, integration and evaluation guides
```

## Design records

22 architecture decision records, each with the alternatives rejected and the
consequences accepted: [docs/adr/](docs/adr/README.md).
