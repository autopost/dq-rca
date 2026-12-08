# ADR-0014: Domain contracts independent of the orchestrator

**Status:** Accepted · **Date:** 2026-12-08

## Context

Components exchange findings, incidents, evidence, diagnoses and plans. LangGraph needs
a state schema with reducers for parallel fan-out.

## Decision

- All cross-component contracts are immutable Pydantic models in `dq_rca.domain`
  (`extra="forbid"`, `frozen=True`). The domain package imports nothing from LangGraph or
  any adapter.
- LangGraph state is a `TypedDict` with reducers (e.g. `Annotated[list[Incident],
  operator.add]`) whose values are domain models.
- LLM outputs are parsed as structured output into these contracts. Invalid output is an
  error that feeds a retry loop; no free text passes between agents.

## Alternatives considered

- **Pydantic models as LangGraph state.** Supported, but reducers and checkpoint
  serialization are simpler with `TypedDict`, and it would couple the domain to the
  orchestrator's state semantics.

## Consequences

- The orchestrator is replaceable (Temporal, Step Functions) without touching contracts.
- Most logic is pure functions over domain types and testable without a graph, a
  database or an LLM.
- Unknown fields fail loudly, which catches malformed LLM output and YAML typos early.
