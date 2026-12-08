# ADR-0003: Hybrid Diagnoser (deterministic prefetch + bounded tools)

**Status:** Accepted · **Date:** 2026-12-08

## Context

The Root-Cause-Diagnoser must explain *why* an incident happened, using lineage, runs,
change events and profile history. The question is who decides what the model sees:
code in advance, the model itself, or both.

## Decision

1. **Deterministic prefetch** loads the context every incident needs: findings, the
   lineage path around the origin, change events for datasets and jobs on that path,
   run events before and after the anomalous batch, and the profile history of affected
   columns.
2. **Bounded read-only tools** let the model drill down: `compare_schemas`,
   `get_profile_history`, `get_upstream_profile`, `get_run_details`, `sample_rows`
   (disabled by policy for PII). The budget is K calls (default 5). The tool set depends
   on the integration level.
3. **Every fact gets an evidence id.** A deterministic grounding check rejects a
   diagnosis that cites an id not present in the collected evidence. The diagnosis is
   then retried with a critique, at most twice.

## Alternatives considered

- **Context-stuffing (one call with everything).** Cheap and deterministic, but
  relevance must be guessed in advance, the prompt grows with the size of the lineage,
  and the model cannot verify a hypothesis.
- **Pure ReAct.** Adaptive, but it spends steps on context that is the same for every
  incident, and it can skip key evidence such as the change log, then produce a
  plausible but wrong answer. Hard to test.

## Consequences

- Obvious context is always present and costs no tool calls. Hypotheses can be verified
  and alternatives ruled out with evidence.
- Context-stuffing is the special case K=0, so the value of agency is measured directly
  by the K ablation (ADR-0005).
- The prefetch policy is itself a design decision and must be justified and tested.
