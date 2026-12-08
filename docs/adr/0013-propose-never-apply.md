# ADR-0013: Propose, never apply; bounded agent loops

**Status:** Accepted · **Date:** 2026-12-08

## Context

The Remediation-Proposer generates SQL and configuration changes. Agent loops (diagnosis
retries, plan revisions) could run indefinitely.

## Decision

- DQ-RCA proposes and never executes remediation. Generated SQL is validated with
  `EXPLAIN` inside a rolled-back transaction and checked against a policy (e.g. no DDL or
  DELETE without a containment step), then handed to a human.
- Plans for severity SEV2 and above require human approval (HITL #2).
- Every loop has a retry budget. Exhaustion produces an escalation with partial results,
  never an endless loop.

## Alternatives considered

- **Auto-apply low-risk actions** (e.g. quarantining a partition). The contract already
  carries `risk` and `reversible`, so the mechanism exists. Granting write authority to
  an agent is a question of trust and governance, not technology, and is out of scope.

## Consequences

- DQ-RCA can safely run against production with read-only access.
- `EXPLAIN` proves schema validity, not that the SQL fixes the data; this is stated as a
  limitation.
