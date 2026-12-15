# ADR-0021: Eval harness, recorded replay, and tolerant decoding of structured output

**Status:** Accepted · **Date:** 2026-12-10

## Context

ADR-0005 fixes what the eval measures. This record fixes how it runs, and what the
first live pilots on `claude-haiku-5-5` changed in the agents.

## Decision

**E1. One lockstep run per scenario, seed and integration level.** Every configuration
at that level (K=0 and K=5) investigates each incident when it opens, one after the
other with the clock stopped, each with its own model, usage tracker and in-memory
checkpointer. Detection does not depend on K, so both configurations see the same
incidents at the same moment, and the simulation runs once instead of twice.

**E2. Every incident is investigated; diagnosis is scored on the primary one**, the
first incident after the onset whose origin is the injected one. A fault with no such
incident counts as a wrong diagnosis. Extra incidents (the L0 alert storm) are
investigated too: their cost is part of the result.

**E3. Results are appended per (scenario, seed, configuration) to `runs.jsonl`.** A
rerun skips finished runs; a budget stop (`--budget`, USD) is checked before every
investigation and keeps everything finished so far. `summary.md` is rebuilt from the
file. Ground truth is read from `sim` by the harness only, after the run.

**E4. Replay records each incident's model responses in order** and plays them back
through `ScriptedChatModel`. Keyed by scenario, seed, configuration and incident id,
not by request hash, so prompt changes do not invalidate recordings. All graph checks
still run on replay; a recording that no longer fits the evidence fails them, and the
demo reports it as stale. Run ids are seeded, so recorded citations stay valid.

**E5. Format failures are counted apart from grounding failures.** A grounding failure
cites evidence that does not exist (a hallucination proxy); a format failure breaks the
submission contract. Conflating them made the first pilot report a hallucination rate
that was really a formatting problem.

**E6. Structured output is made easier to produce, and its encoding is forgiven.** The
pilots showed Haiku placing nested arguments at the wrong level and sending arrays as
JSON strings, sometimes with stray closing brackets (`'["a", "b"]}]'`). Three changes:

- Tool schemas are inlined (no `$defs` references): one self-contained tree.
- A malformed submission is answered with the expected shape, not only error paths.
- JSON-encoded arrays and objects are decoded before validation, taking the leading
  JSON value only when nothing but closing brackets follows it.

The content is validated exactly as strictly as before; only the encoding is
forgiven. Remaining format failures are retried and reported (`Well-formed 1st try`).

**E7. Citations are reduced to the evidence ids they contain.** With tools, Haiku
annotated its citations (`"run:8e09...: job completed"`, `"lineage:raw.orders: fed by
src.orders_service only"`). The ids existed, but the grounding check compared whole
strings, rejected them, and the model repeated the style on every retry until the
incident escalated. Ids are now extracted by their known prefixes (they contain no
spaces) and each must still exist exactly; a citation with no id is kept as written and
fails. `schema_diff` ids use 8-character run prefixes, which the model otherwise
produced on its own.

## First full run (before E7 and ADR-0022)

Commit `a2d1fbe`, 21 scenario runs, $0.77, 0 false alarms. Kept as the "before" point:

| Config | RCA top-1 | RCA top-3 | Attribution | Grounded w/o retry | Escalated |
|---|---|---|---|---|---|
| L0/K0 | 16/18 | 18/18 | n/a | 59/67 | 1/67 |
| L0/K5 | 12/18 | 12/18 | n/a | 34/67 | 12/67 |
| L1/K5 | 9/18 | 13/18 | n/a | 12/18 | 4/18 |
| L2/K0 | 14/18 | 16/18 | 9/9 | 14/18 | 1/18 |
| L2/K5 | 12/18 | 13/18 | 8/9 | 8/18 | 3/18 |

More integration and more tools looked worse. Two causes, neither in the model's
reading of the data: annotated citations rejected by the grounding check (almost every
K=5 escalation; fixed by E7), and `late_arrival` diagnosed when the data had not yet
arrived, where an outage and a delay cannot be told apart (0/3 at L1 and L2; fixed by
re-diagnosis on arrival, ADR-0022).

## Second full run (after E7 and ADR-0022)

Commit `0456295`, same scenarios and seeds, $0.79, 0 false alarms. Full tables in
`evals/results/2026-12-10_claude-haiku-5-5/summary.md`:

| Config | RCA top-1 | RCA top-3 | Attribution | Grounded w/o retry | Plan valid 1st try | Cost |
|---|---|---|---|---|---|---|
| L0/K0 | 17/18 | 18/18 | n/a | 67/67 | 57/66 | $0.194 |
| L0/K5 | 16/18 | 17/18 | n/a | 48/67 | 49/65 | $0.292 |
| L1/K5 | 17/18 | 17/18 | n/a | 18/21 | 5/20 | $0.125 |
| L2/K0 | 15/18 | 17/18 | 8/9 | 20/21 | 15/20 | $0.070 |
| L2/K5 | 16/18 | 17/18 | 9/9 | 21/21 | 11/21 | $0.111 |

At L1 and L2 the denominators of per-investigation metrics are 21: `late_arrival`
incidents are investigated twice, once more when the data arrives (ADR-0022).

Reading it:

- Every configuration now finds the cause in 15 to 17 of 18 faults; `late_arrival` went
  from 0/3 to 3/3 at L1 and L2/K0. With three seeds per scenario, a difference of one or
  two faults between configurations is noise, not a ranking.
- Tools no longer cost accuracy, and they pay off where the prefetch is thin: L1/K5
  (no run metadata) reaches 17/18, up from 9/18.
- The remaining misses are spread out; the weakest scenario is `partial_null_bug` at
  L0 (no lineage, so no way to tell a job bug from bad input).
- First-try plan validity is low with tools (5/20 at L1/K5), yet after retries 191 of
  192 plans are complete (the exception is one L0/K5 plan). In the recorded L2/K5
  plans, the checks rejected two statements in one action; job commands written as SQL
  (`RE-RUN`, `REBUILD`); and four malformed submissions (a missing `rationale`, a phase
  outside the three allowed).
  These are the errors ADR-0020 exists to catch before a human sees the plan.

## Repeat of L1/K5 (plan rejections recorded)

The second run left L1/K5 with 5/20 plans valid on the first try, against 11/21 to
57/66 elsewhere, and recorded no reasons. The harness now stores the critique of every
rejected diagnosis and plan (`diagnosis_rejections`, `plan_rejections` in `runs.jsonl`),
and L1/K5 was run again at commit `c2c0c84` with its responses recorded
(`evals/results/2026-12-15_claude-haiku-5-5_L1-K5/`, $0.11):

| Run | RCA top-1 | RCA top-3 | Grounded w/o retry | Plan valid 1st try | Plan complete |
|---|---|---|---|---|---|
| Second run | 17/18 | 17/18 | 18/21 | 5/20 | 20/20 |
| Repeat | 17/18 | 18/18 | 17/21 | 16/20 | 20/20 |

Same model, scenarios, seeds and agent code; only the logging differs. The 5/20 was
run-to-run variance, not an effect of missing change events or of the tool budget, and
first-try plan validity over about 20 plans cannot rank configurations.

The rejections of the repeat, 8 in 5 investigations:

- job commands or prose in a `backfill` artifact (3): `RERUN …` twice, and a sentence
  starting "Once staging b0031 is rebuilt…";
- a missing `rationale` (4, in two investigations);
- one `EXPLAIN` failure: `payment_status` taken from `raw.payments` instead of
  `staging.orders_enriched`.

Three of the five are `late_arrival`, where the natural fix is a re-run: the limitation
recorded in `docs/investigation.md`. One of them, the revision of `late_arrival` seed 1,
omitted `rationale` three times and escalated without a plan. Plan metrics count only
investigations that ended with a plan, so it appears in neither numerator nor
denominator; it shows only as an escalated incident.

## Alternatives considered

- **Separate lockstep runs per configuration.** Simpler code, twice the simulation
  time, and K=0 and K=5 would no longer be guaranteed to see identical incidents.
- **Score every incident against the fault's cause.** At L0 a downstream incident's
  correct answer is arguably "symptom of an upstream fault", which the cause enum
  cannot express; scoring the primary incident keeps correctness categorical.
- **Ask the model for JSON in text and parse it.** Loses the forced tool call that
  lets the graph enforce the budget and the single submission (ADR-0019).
- **Lenient validation (accept and repair any shape).** Would hide real contract
  violations; only the transport encoding is forgiven.

## Consequences

- The eval runs unattended on a laptop and can be resumed; cost is bounded up front.
- `make demo` works without a key, from responses recorded by `make eval`.
- Prompt and schema changes made from pilots on `column_rename` are generic (shape,
  encoding), not scenario-specific, to avoid tuning to the evaluation set.
