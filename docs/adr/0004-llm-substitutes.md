# ADR-0004: ScriptedLLM for tests, real model for eval, recorded replay for demo

**Status:** Accepted · **Date:** 2026-12-08

## Context

Graph tests must verify routing, retries, grounding, HITL interrupts and escalation.
A real LLM in CI needs secrets (unavailable to forks), is non-deterministic and costly,
and cannot produce edge cases such as hallucinated evidence ids on demand. The public
demo must run without an API key.

## Decision

- **Graph tests:** `ScriptedLLM`, a `BaseChatModel` test double whose responses each
  test declares, including deliberately invalid ones.
- **Evaluation:** real model only (ADR-0005).
- **Keyless demo:** responses recorded from a real eval run, keyed by scenario and graph
  node, and labeled as replay in the output.

## Alternatives considered

- **Request-hash cassettes (VCR-style).** Every prompt change invalidates the cassette
  and requires a re-record with a key. Diffs are noisy, edge cases still cannot be
  produced on demand, and replaying past answers does not detect regressions.

## Consequences

- CI is deterministic, fast and keyless. Guardrails are tested against failures a real
  model produces only rarely.
- Tests say nothing about answer quality; that is the eval's job, and the docs say so
  explicitly (docs/evaluation.md).
- Recorded demo responses go stale when prompts change and are refreshed by the next eval.
