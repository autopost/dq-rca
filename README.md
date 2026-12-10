# DQ-RCA — Root-Cause Analysis for Data-Quality Incidents

An agentic system that watches a data pipeline, detects data-quality incidents
(anomalies, schema drift, volume and freshness problems), diagnoses the probable root
cause, and proposes remediations with explanations a human can review.

Detection is deterministic statistics over table profiles. LLM agents (orchestrated with
LangGraph) do what statistics cannot: reason over lineage, runs and recent changes to find
*why* something broke, and propose *how* to fix it, grounded in cited evidence.

> **Status: under construction.** The architecture-first README with diagrams lands once
> the agent graph is in place. Until then, the design is documented in:
>
> - [docs/adr/](docs/adr/README.md): architecture decision records
> - [docs/integration.md](docs/integration.md): what DQ-RCA needs from a host platform
> - [docs/evaluation.md](docs/evaluation.md): testing and evaluation strategy

## Development

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make install   # dependencies
make up        # PostgreSQL with schema from sql/
make check     # lint, type check, unit tests
make test-integration                     # simulated pipeline end to end (needs `make up`)
```

Run the simulated pipeline with one injected fault:

```bash
uv run dq-rca sim list                    # scenarios and their true causes
uv run dq-rca sim run unit_change --seed 2
```

Run a scenario through detection and classification (deterministic, no LLM), with
DQ-RCA advancing in lockstep with the simulated pipeline:

```bash
uv run dq-rca detect column_rename --seeds 1               # incidents and their findings
uv run dq-rca detect all --seeds 1-3 --level L0 --level L1 # detection summary per level
```

Investigate with the agents on the live model (`claude-haiku-5-5`; needs
`ANTHROPIC_API_KEY` in `.env`, about $0.005 per incident). Incidents that need a human
pause durably while the simulation goes on; answer them afterwards:

```bash
uv run dq-rca investigate column_rename --seed 1 --level L2
uv run dq-rca incidents                                     # status, and what each waits for
uv run dq-rca report 'inc:b0031:raw.orders'                 # the full report as Markdown
uv run dq-rca resume 'inc:b0031:raw.orders' --reject "repair b0031 with a SQL backfill"
uv run dq-rca resume 'inc:b0031:raw.orders' --approve
```

Evaluate against ground truth, and replay recorded responses without a key:

```bash
make eval            # 7 scenarios x 3 seeds x 5 configs on Haiku; resumable, BUDGET=3.0 USD
make demo            # column_rename with recorded responses; SCENARIO=unit_change SEED=2
```

## Repository layout

```
config/            catalog.yaml (owners, tiers, data contracts), scenarios/ (fault injection)
sql/               schema, split by owner: pipeline, meta, state, simulation
src/dq_rca/
  domain/          Pydantic contracts shared by all components; no I/O
  ports/           interfaces to the outside world
  adapters/        port implementations (Postgres profiler and store, YAML catalog, ...)
  generator/       synthetic pipeline and fault injection (the observed system)
  detection/       Monitor: declared and learned checks over profiles
  classification/  Anomaly-Classifier: correlation over lineage, severity, deduplication
  runtime/         when to profile and classify: run events, watermarks, timer windows
  agents/          Diagnoser (prefetch, tools, grounding), Remediation-Proposer
  graph/           incident graph: one LangGraph thread per incident
  reporting/       incident reports
  evaluation/      eval harness
tests/             unit, graph and integration tests
docs/              ADRs, integration and evaluation guides
```
