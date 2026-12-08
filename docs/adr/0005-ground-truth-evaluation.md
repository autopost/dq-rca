# ADR-0005: Ground-truth evaluation with L × K ablation

**Status:** Accepted · **Date:** 2026-12-08

## Context

Faults are injected by our own generator, so the true origin, cause and causal change
of every incident are known. That makes quality measurable rather than anecdotal.

## Decision

Evaluate 6 fault scenarios plus a `clean` control, 3 seeds each, across 5
configurations on two axes:

- **L (integration level):** what information DQ-RCA has (L0, L1, L2).
- **K (tool budget):** whether the model may look for more (K=0, K=5).

Configurations: `L0/K0`, `L0/K5`, `L1/K5`, `L2/K0`, `L2/K5`. One variable changes at a
time. Correctness is categorical (cause enum, dataset id, change id). Results are
reported as fractions with model id, date and commit. Details: docs/evaluation.md.

## Alternatives considered

- **No eval.** Quality would rest on curated demo output.
- **LLM-as-judge for free text.** Adds a second non-deterministic layer that itself
  needs validation.
- **Full L × K grid.** More runs; the selected points already answer the questions that
  matter (value of integration, value of agency with full and minimal information).

## Consequences

- The README can show the value of lineage, change events and agency in numbers.
- HITL during eval is answered by an auto-responder that never uses ground truth.
- The eval is optimistic by construction (same author for faults and detectors). This
  is mitigated by randomized parameters, distractor changes and planned held-out
  scenarios, and stated as a limitation.
