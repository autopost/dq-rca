# ADR-0002: Deterministic Anomaly-Classifier

**Status:** Accepted · **Date:** 2026-12-08

## Context

The Anomaly-Classifier turns findings into incidents: it correlates related findings,
chooses the origin, and assigns severity. Severity decides routing and whether a human
must approve the remediation plan.

## Decision

Implement the classifier as deterministic code. Correlation and origin come from
lineage (`LineageGraph.most_upstream`). Severity comes from a table over deviation score,
effective tier and blast radius, and the classifier writes a human-readable
`severity_rationale`.

## Alternatives considered

- **LLM classifier.** Makes routing non-deterministic. The same incident could page
  on-call on one run and not on the next, and that cannot be unit-tested. The task needs
  graph traversal and table lookup, not reasoning.
- **Deterministic classifier plus LLM-written description.** Adds a call per incident for
  text that the template rationale already covers.

## Consequences

- Classification is reproducible and fully covered by unit tests without an LLM.
- "Agent" in this system means a node in the graph, not necessarily an LLM call. Only
  the Diagnoser and the Proposer use an LLM.
- Severity rules must be tuned by hand. They are explicit and reviewable.
